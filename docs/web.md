# Web app

The hosted beta: an instructor signs in with Google or a university Microsoft account,
uploads a PDF, watches it convert, reviews the uncertain fixes and downloads one
accessible HTML file. One FastAPI process serves the pages and runs the background workers
(ADR 0004).

Code: `src/readablestem/web/`. Tests: `tests/test_web_*.py`.

## Run it locally

```
uv sync --all-groups
cp .env.example .env            # then set the values below
uv run readablestem users allow you@example.org --admin
uv run readablestem serve --reload # http://127.0.0.1:8000
```

A verbatim copy of `.env.example` loads (blank values mean "not set"). Minimal `.env`
for local work (SQLite under `.local/`, no Google, and no OpenAI key: `FAKE_MODELS`
answers every model request offline with placeholder output, so the whole flow runs
for free; drop it and set `OPENAI_API_KEY` for real conversions):

```
ENV=dev
DEV_LOGIN_ENABLED=true
FAKE_MODELS=true
ADMIN_EMAILS=you@example.org
CONTACT_EMAIL=you@example.org
```

Without `FAKE_MODELS` and without a key, jobs fail with `model_not_configured` ("Conversions
are not set up on this server yet") rather than a generic error.

`/dev-login` then signs you in with any allowlisted email and no password (with
`SIGNUP_MODE=open` any email: a new one gets an account, in the open tier; "Sign-up modes
and access tiers"). In dev and
test the tables are created on start-up; there is no session secret, so a random one is
made per process and a restart (or `--reload`) signs everyone out.

`readablestem serve` runs `uvicorn readablestem.web.app:served_app --factory`. Options:
`--host` (default 127.0.0.1; use 0.0.0.0 in a container), `--port` (default `$PORT` or
8000), `--reload`.

## Settings the web app uses

All live in `readablestem.config.Settings` (environment or `.env`). The defaults below are
the code's. What production runs is in the production profile (`src/readablestem/ops/production.profile.toml`): every behavior setting with its production
value and where that value came from. This page does not repeat those values.

| Setting | Used for |
|---|---|
| `ENV` | `dev`, `test` or `prod`. Production refuses to start without its limits and secrets (`Settings.check_production`, plus `web.app.check_web_secrets`, which also refuses empty secrets) |
| `DATABASE_URL` | SQLite locally, Postgres (`postgresql+psycopg://...`) in production |
| `SESSION_SECRET` | Signs the session cookie. Required in production, at least 32 characters (e.g. `python -c 'import secrets; print(secrets.token_urlsafe(48))'`) |
| `SESSION_SECRET_PREVIOUS` | Optional, comma-separated earlier secrets, accepted when checking a session cookie and never used to sign (`web.app.RotatingSessionMiddleware`). Each entry at least 32 characters in production. Steps: [security.md](security.md), "Rotating the session secret" |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Google sign-in. Without them the "Sign in with Google" button is hidden |
| `MS_CLIENT_ID`, `MS_CLIENT_SECRET`, `MS_ALLOWED_TENANTS` | Microsoft (Entra ID) sign-in, on only with all three set; tenants are directory ids, comma-separated. Half of them set refuses to start (`check_production`, any environment). See "Sign-in, sessions and CSRF" |
| `FEATURE_WORD_SOURCE` | Off by default. Reads a `.docx` from the file itself with pandoc in the sandbox, in place of a LibreOffice PDF; the PDF route stays the fallback for what the reader does not take. See "Word files read from the file" |
| `FEATURE_COURSE_GRANTS` | Off by default. Course grants (WS27.1, `web/shares.py`, `routes/courses.py`): the owner of a course gives a person, by the address they sign in with, the right to `view` or `review` every document in it, now and later. Off, the course page has no People row, `/courses/{id}/people...` answer 404, and a `course_grants` row that exists gives no right. See "Course grants" below and docs/deploy-railway.md, "Before `FEATURE_COURSE_GRANTS` is turned on" |
| `OFFICE_INPUT_ENABLED`, `SOFFICE_PATH`, `OFFICE_TIMEOUT_S` | Word and PowerPoint uploads (T3-30). On by default but taken only where LibreOffice is installed (`SOFFICE_PATH`, else `soffice` on `PATH`); `OFFICE_TIMEOUT_S` (90) is how long LibreOffice may take for one file. See "Uploads and limits" |
| `FEEDBACK_QUESTIONS_ENABLED`, `EVENTS_ENABLED` | The two questions after a download, and content-free usage events (`events` table; see "Usage events"). Both on by default; the questions are stored as events, so they need both |
| `FEEDBACK_URL` | Where the footer's "Send feedback" link goes (http or https only). Unset: an email to `CONTACT_EMAIL`. A form service here is a new data processor: name it in the privacy notice first |
| `BASE_URL` | Builds the OAuth redirect URIs, `${BASE_URL}/auth/callback` (Google) and `${BASE_URL}/auth/microsoft/callback` (Microsoft). Production: `https://readablestem.com`, so Google's redirect URI is `https://readablestem.com/auth/callback` |
| `SIGNUP_MODE` | `allowlist` (the default: only people an admin added may sign in) or `open` (anyone with a verified Google identity, or an allowed Microsoft one, gets an account at the first sign-in). See "Sign-up modes and access tiers" |
| `OPEN_TIER_DAILY_PAGE_QUOTA` (150), `OPEN_TIER_DAILY_REREADS` (30) | What an open-tier account may do per UTC day: pages to convert, and model reads from the review screen (a region marked as an equation, a table cell read as math). Invited accounts keep `PER_USER_DAILY_PAGE_QUOTA` and have no read allowance beyond the rate limits |
| `MAX_NEW_ACCOUNTS_PER_DAY` (100) | Accounts open sign-up may make per UTC day, for the whole service (`signup_days`). 0 pauses sign-up |
| `OPEN_TIER_DAILY_SPEND_CAP_USD` (4.00) | The pool of the day's model spend that open-tier accounts' documents share. It sits inside `DAILY_SPEND_CAP_USD`, not on top of it. 0 closes it |
| `OPEN_TIER_USER_DAILY_SPEND_CAP_USD` (1.00) | The part of that pool one open-tier account may use per UTC day. A document that reaches it keeps all its pages, the rest as pictures that can be converted the next day; its owner's uploads and queued jobs wait for the next day |
| `ADMIN_EMAILS` | Comma-separated; made allowed admins at every start-up |
| `DEV_LOGIN_ENABLED` | Enables `/dev-login` (only with `ENV=dev` or `test`) |
| `DAILY_SPEND_CAP_USD` | Global model spend per UTC day (`spend_days`) |
| `PER_USER_DAILY_PAGE_QUOTA` | Pages per invited user per UTC day (`quota_days`); open-tier accounts have `OPEN_TIER_DAILY_PAGE_QUOTA` instead |
| `STORAGE_PER_USER_MB` (300), `STORAGE_OPEN_TIER_MB` (250), `STORAGE_GLOBAL_MAX_MB` (2000) | Stored-bytes caps (`web/storage.py`, docs/operations.md "How much the uploads weigh"): per person by tier, counted with the quota checks in the job's own transaction, and for the database as a whole, 40% of its volume (over it, uploads get a 503 until the purge has caught up) |
| `MAX_UPLOAD_MB` (50), `MAX_PAGES_PER_JOB` (100), `MAX_CONCURRENT_UPLOADS` (3) | Upload limits (the last: uploads checked and stored at once per instance, one per user) |
| `MAX_LARGE_UPLOAD_MB` (100), `MAX_SOURCE_PAGES` (500) | A file over the limits above, up to these, is kept so its pages can be chosen and converted in parts ("Large files in parts"); `MAX_LARGE_UPLOAD_MB` is also the most one upload request may carry, files together (Railway documents no request-size limit). Equal to the limits above, they turn the feature off: such files are refused |
| `FEATURE_LATEX_SOURCE` | Takes `.tex` files and zips of a LaTeX project ("LaTeX source" below, ADR 0008). Off by default (production's value: the production profile; the start-up sandbox probe passes on Railway with the Landlock backend); needs the image built with `INSTALL_LATEXML` and a PASS from `readablestem ops sandbox-probe` |
| `MAX_USD_PER_JOB` ($6.00), `MAX_MODEL_CALLS_PER_JOB` (1200) | Per-job budget given to the model client (all attempts together). |
| `MAX_USD_PER_PAGE`, `MAX_MODEL_CALLS_PER_PAGE` | Lower the per-job caps for short documents: a job may use at most this much per page of its upload (code defaults $0.30 and 80; with `MODEL_PROVIDER=anthropic`, as in production, the dollar default is $1.00), so one dense page cannot use a long document's allowance |
| `FEATURE_IMAGE_PAGES`, `IMAGE_PAGES_MODEL`, `IMAGE_PAGES_USD_PER_PAGE` ($0.25), `IMAGE_PAGES_MAX_USD_PER_JOB` ($7.50), `ANTHROPIC_EFFORT_IMAGE_PAGES`, `IMAGE_PAGES_TIMEOUT_S`, `IMAGE_PAGES_DPI`, `IMAGE_PAGES_OMISSION_CHECK` (default on), `IMAGE_PAGES_RECOVER_OMISSIONS` (default on), `IMAGE_PAGES_VECTOR_CHECKS` (default on: on handwriting stored as vector strokes, ink no block accounts for is looked for in the strokes, docs/layout.md) | Scanned and handwritten pages read from an image of the page (ADR 0007, "Scanned and handwritten pages on request" below); the omission check makes writing the reading left out a required decision, and the recovery reads such a stretch from a picture of just that part so it is converted instead; a second reading of each `medium` block with a formula from a picture of its line was tried and removed (docs/eval-handwriting.md, "Root causes and fixes"). The flag only offers the upload option; the model is the main one unless `IMAGE_PAGES_MODEL` says otherwise; a job that asked may spend `IMAGE_PAGES_USD_PER_PAGE` a page, at most `IMAGE_PAGES_MAX_USD_PER_JOB`, when that is more than `MAX_USD_PER_JOB` and `MAX_USD_PER_PAGE` allow |
| `MODEL_PROVIDER`, `OPENAI_API_KEY`, `MAIN_MODEL`, `CHEAP_MODEL` | Which provider answers (`anthropic` is the default, and what production runs), and the key and models of `openai` |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MAIN_MODEL`, `ANTHROPIC_CHEAP_MODEL`, `ANTHROPIC_WORKSPACE_ID`, `ANTHROPIC_EFFORT_MAIN`, `ANTHROPIC_EFFORT_CHEAP` | With `MODEL_PROVIDER=anthropic`: the key (required in production instead of `OPENAI_API_KEY`), the models per role (defaults in `config.py`), the workspace id an organization-level key needs, and how hard the models think. `MAIN_MODEL`/`CHEAP_MODEL` are then not used. docs/deploy.md, "Using Claude" |
| `FAKE_MODELS` | Dev and test only: every model request is answered by the offline client (placeholder output), so the app runs end to end without an OpenAI key. Refused in production |
| `MODEL_ANSWERS_FILE`, `MODEL_ANSWERS_OFFLINE`, `MODEL_ANSWERS_LIVE_USD` | Dev and test only: the real client sits behind a JSON-lines file of recorded answers (`eval/answers.py`, the format `eval pipeline --answers` uses). A recorded request is answered from the file at no cost; any other is asked and appended, so a walkthrough or browser test pays for each answer once. With `MODEL_ANSWERS_OFFLINE=true` a missing answer is refused instead of asked, so a replay spends nothing. `MODEL_ANSWERS_LIVE_USD` is the most one process may pay for answers the file lacks: once that is spent a missing answer is refused in the same way, and replayed answers do not count. A replay also needs no room under `DAILY_SPEND_CAP_USD`: uploads and the worker are not held back by the headroom a live call needs (`web.spend.conversion_headroom_usd`), so a copy of the server with a $0.01 cap still converts. Conversions and review-screen re-reads are both recorded. Ignored with `FAKE_MODELS`; refused in production. Keep the file outside the repository |
| `RETENTION_HOURS`, `OPT_IN_RETENTION_DAYS` | When a job is deleted: 24 h after the last activity, 7 days if the user keeps it, 30 days from upload if they also let ReadableSTEM look at the results (`web/retention.py`) |
| `RUN_WORKER`, `WORKER_POLL_S`, `CONVERSIONS_AT_ONCE` | Run the worker threads in this process; queue poll interval (an upload or a new part wakes them at once, so this is only the wait between looks at an idle queue); how many documents convert at once: 2, or 1 to go back to one after the other with a restart |
| `SOURCE_URL`, `CONTACT_EMAIL` | Footer "Source code" link (the AGPL source offer; the license sentence is on /terms, ADR 0003 addendum); contact on the 403, privacy and terms pages |

## Routes

The routes themselves are the decorators in `web/routes/*.py`; that is the list. This table says who may
call the main ones and what isn't obvious from the code. It leaves out routes described in the section of
their feature (sharing, courses, sign-in) and the SEO and file routes, so a route missing here is not a
route that does not exist. `tests/_routes.py` names the routes the tests answer. In the Who column,
`owner`, `review` and `view` are what a document's routes need (`routes.jobs.job_access`; "Sharing a
document" below): the owner always has it, and a person the owner shared the document with has it if their
right is that one or a higher one (`view` < `review` < `owner`). `signed in` routes are about the person's
own account and lists.

**Public pages.** What they show is in their templates and DESIGN.md; the facts on them come from the
settings and from one text for each fact ("The demo and the public pages").

| Method and path | What |
|---|---|
| GET `/` | The landing page |
| GET `/demo`, `/demo/source.pdf` | The stored demo (`web/demo/index.html`) under the sandbox CSP, with an `ETag` and `Cache-Control: public, max-age=3600` ("Security headers"), or a page saying it is being prepared; the page of the PDF it was made from |
| GET `/demo/listen` | "Listen as a student" for the demo; `noindex`, read-only |
| GET `/demo/pictures/{element_id}` | One picture of the demo, for `/demo/listen`; any other name is a 404. `Cache-Control: public, max-age=3600`, as `/demo` |
| GET `/demo/compare`, `/demo/compare/document.css`, `/demo/compare/pictures/{name}.png` | A few pages of the demo beside their PDF (`routes/demo_compare.py`) |
| GET `/showcase`, `/showcase/{rel}` | 301 to where that page of the old static site went (`OLD_SHOWCASE` in `routes/discovery.py`), else to `/demo/compare` |
| GET `/guides` and the guides | The list is `seo.GUIDES`, also in the sitemap, `llms.txt` and the footer. Pages name LaTeX source as an input only when `latex_source` is on |
| GET `/limits`, `/pricing` | Accuracy and limits; that the beta is free, with the same limits (`_upload_limits.html`) |
| GET `/help`, `/help/review`, `/help/latex`, `/help/posting` | The help pages (`_help_pages.html` is the list each ends with). `/help/latex` reads the limits and the refused lists the upload checks use, and says so when LaTeX source is off |
| GET `/privacy`, `/terms` | The legal pages. `readablestem ops launch-check` lists any unfinished wording left on the public pages |
| GET `/privacy/retention` | The retention summary for an office, one HTML file as a download (`retention_summary.html`) |
| GET `/for-accessibility-offices`, `/for-accessibility-offices/summary` | The page for an accessibility or procurement office (`web/offices.py`) and the same facts as one self-contained HTML file to print (`offices_summary.html`, inline style, no script, `VIEW_CSP`, not indexed). Neither makes a conformance claim (`tests/test_web_offices.py`) |
| GET `/security` | What is stored and who receives it, access, file handling, what was and was not tested. Everything depends on the settings (`offices.offices_context`) |
| GET `/status` | Whether conversions are open, whether the AI service answers (`provider_health.observed`: the last 10 minutes of this server's own requests, and says so when there were none), documents waiting and converting; numbers only; 503 when the database does not answer. `?refresh=1` reloads it every minute, only when asked for |
| GET `/favicon.ico`, `/apple-touch-icon.png`, `/site.webmanifest` | The icons at the root and the web app manifest. Every icon and the social card is drawn from `static/icon.svg` by `scripts/brand_icons.py` |
| GET `/.well-known/security.txt` | Where to report a vulnerability (RFC 9116): GitHub's private reporting and the contact address, valid for 180 days from the request |
| GET `/style` | Dev and test only: the tokens and components on one page for the screenshot and axe checks; 404 in production (`web/dev_only.py`) |

**Who holds what** is one partial, `_who_holds.html`: for each company, what it receives and for how long,
from `web/recipients.py`, `sent_material` and the retention settings. The offices page, `/security` and the
two downloads include it, so they can't name different data, companies or times. `_retention_table.html`
(the privacy notice and the retention summary) has the cases by which a document is deleted.

**Signing in and the account**

| Method and path | Who | What |
|---|---|---|
| GET `/login` | anyone | Sign-in page, with the consent when sign-up is open. |
| POST `/login`, `/login/microsoft` | anyone | Redirect to Google or Microsoft (CSRF-checked form); 503 when Microsoft sign-in is not set up |
| GET `/auth/callback` | Google | Finishes sign-in; with open sign-up a new verified address gets an account (303 to `/app`); 403 page if not allowlisted (allowlist mode), blocked (open mode) or email not verified; 503 when the day's new accounts are used up; 429 when one address has made too many accounts |
| GET `/auth/microsoft/callback` | Microsoft | The same for an allowed tenant's address; 403 page if the organization is not set up for the beta or the person is not allowlisted or is blocked, 400 for any token that fails a check. With `admin_consent` (an IT admin back from the approval link, deploy.md, "Microsoft sign-in app"): a notice on `/login`, nothing else |
| GET, POST `/dev-login` | dev/test only | Any email, no password; the mode and the allowlist still apply |
| GET `/account` | signed in | The address and name held, the access tier, today's limits, deleting the account ("Sign-up modes and access tiers") |
| POST `/account/keep-default`, `/account/name` | signed in | Whether the upload form's 7-day box starts checked (changes no document already uploaded); the name shown to people a document is shared with |
| GET, POST `/account/delete` | signed in | Only a POST with `confirm=yes` erases the account and everything of theirs, signs them out and goes to `/` |
| POST `/logout` | signed in | Clears the session |

**Documents, uploads and lists**

| Method and path | Who | What |
|---|---|---|
| GET `/app?revises=` | signed in | My documents, then the upload form; with `revises=<job id>` of the person's own finished document, the form for a revised version of it ("Revised versions" below) |
| GET `/app/documents?v=&course=` | signed in | The list alone, polled by htmx (204 while unchanged); with `course=` only that course's documents |
| POST `/jobs` | signed in | Upload of one file or several ("Uploads and limits"): 303 to `/jobs/{id}` for one file, to `/uploads/{id}` when it is kept for choosing its pages, to `/app/batch/{id}` for several |
| GET `/app/batch/{id}`, `/app/batch/{id}/download` | owner | "The batch page" below. `/app/upload/{id}` is the old address and redirects |
| GET `/app/download`, `/courses/{id}/download` | owner | One zip of ready documents ("Several files, courses and download all") |
| GET `/uploads/{id}`, `/uploads/{id}/preview?parts=`; POST `/uploads/{id}` | owner | "Large files in parts" below. The POST answers 400 for pages that can't be used, 413 for a part over the size limit, 429 for the quota or the caps |
| POST `/uploads/{id}/delete` | owner | Only `confirm=yes` deletes it; any other POST shows the question |
| POST `/sample` | signed in | "The sample document" below |

**One document**

| Method and path | Who | What |
|---|---|---|
| GET `/jobs/{id}` | view | The job page |
| GET `/jobs/{id}/status?v=`, `/jobs/{id}/progress?v=` | view | Fragments for htmx polling (204 while unchanged). Opened directly (no `HX-Request` header) they redirect to the job page: a fragment is never a page (`web/poll.py`) |
| GET `/jobs/{id}/view` | view | The student page inline, sandboxed. A draft carries its banner, and a person who can only view gets no draft. A long one comes words first ("The student page, words first") |
| GET `/jobs/{id}/view/{right}/{name}` | the address | One large picture of that page. No session: the address says who asks, and their access is checked again ([security.md](security.md)) |
| GET `/jobs/{id}/preview` | view | The same HTML for the frame on the job page (`security.PREVIEW_HEADERS`: ours alone may frame it, sandboxed). Drawn by a page and not opened by a person, so it doesn't mark the document as looked at (`Job.seen`), isn't counted as a view and restarts no clock |
| GET `/jobs/{id}/listen` | view | "Listen as a student" below; 409 until the job is done |
| GET `/jobs/{id}/crops/{element_id}.png` | view | The stored picture of one equation, figure or table; with `?size=student`, or `?size=photo` for a picture that is a JPEG in the student file, the student file's own smaller picture (`pipeline/figure_images.py`), which Listen shows; any other `size` gives the original |
| POST `/jobs/{id}/cancel` | owner | A queued job stops at once (`canceled`) and its pages come back when they were counted today; a running one ends at the worker's next reservation or beat, with nothing given back. The upload is kept, and the retry route starts it again without using a try. A finished document that was being converted again is finished again, with the file it had |
| POST `/jobs/{id}/retry` | owner | The same job goes back in the queue ("Trying a document again"); 409 when it is not stopped or has had its 3 tries, 429 with too many documents waiting or converting |
| POST `/jobs/{id}/read-pages` | owner | Converts it again with its scanned and handwritten pages read (`states.read_pages_step`) |
| POST `/jobs/{id}/cut-off` | owner | Go on with the pages a cut-off file has ("The job page") |
| POST `/jobs/{id}/language`, `/title`, `/contact` | owner | Settings of the student page; the HTML is made again |
| POST `/jobs/{id}/read-through` | review | "I have read it against the PDF" (`read=yes`), or taken back (`read=no`); the HTML is made again |
| POST `/jobs/{id}/keep` | owner | The deletion time becomes seven days from now; 429 and nothing changed when that would put the person over the 40 kept documents |
| GET, POST `/jobs/{id}/draft?format=&course=` | review | Asked before a draft leaves (`web/output.py`). The POST makes a confirm token (signed, for this job and its current `output_version`, 10 minutes) and 303s to the download with it. Every single download of a draft without a valid token 303s to the GET, so a typed address can't skip the question. The file's name then ends in `-draft`, its head carries `<meta name="readablestem-state" content="draft">` and its `main` opens with the draft banner, in every file type. 403 for a person who can only view |
| GET `/jobs/{id}/download`, `/download/canvas`, `/download/cartridge`, `/download.docx`, `/download.epub` | view | The files (docs/output.md). Another person's or an expired job is 404, one that is not done 409. The file is made again first when a review write left it out of date; the owner's download restarts the deletion clock and each is recorded with its file type. The Canvas form is a plain GET (`?course=<digits>` adds `canvas-page.html`; a bad number is 400). Word and EPUB are built once for each version and kept (`web/export_store.py`, a `blobs` row of kind `export`); Word answers 503 without pandoc or while two are being made, 409 when the file can't be made |
| GET `/jobs/{id}/combine`, `/jobs/{id}/combine/parts` | owner | One file from the finished parts of a source (docs/output.md "Combining the parts of a long source"); a part with a decision open is held back. With fewer than two such parts the first answers with the second: the combine page, a row for each part with its state and what it still needs |
| GET, POST `/jobs/{id}/feedback` | owner | "After a download" below, on a page of its own (404 when the questions are off) |
| GET, POST `/jobs/{id}/report` | review | Report a problem with an item or the document (`routes/reports.py`) |
| GET `/jobs/{id}/record`, `/jobs/{id}/record.csv` | view | "The review record" below; finished jobs only (409 otherwise); changes nothing |
| GET, POST `/jobs/{id}/delete` | owner | Only a POST with `confirm=yes` deletes the job and everything made from it (WCAG 3.3.4) |

**Confirmations.** Everything that deletes or takes access away asks first on a page of its own
(`page-confirm` body class): one question as the heading, what is lost, and two choices of the same size.
Where the question names an address, a POST without `confirm=yes` answers with it, so no address is in a
URL. `_delete_notes.html` (what deleting does not reach: backups, what was already sent to the providers)
is on the pages that delete stored documents, files, a course or the account; removing access deletes
nothing, so those pages don't carry it.

**Reviewing**

| Method and path | Who | What |
|---|---|---|
| GET `/jobs/{id}/review?item=&page=&accepted=1&cell=&note=&tools=1&change=` | review | "Review screen" below. `cell` (`r1c2`) opens that cell's form on a table; `note` (`link_text_unclear:p3-e4`) the panel of a notice about text; `tools=1` the page tools and `change=<element>` the text open in them; `mode=page` with `page=` shows a page's tools as the first panel, with no decision above; `add`, `left`, `top`, `right`, `bottom` describe a region to add |
| GET `/jobs/{id}/review/list?kind=&page=&part=&at=` | review | Every fix as a list ("Review at scale"). `kind` and `page` narrow what needs a decision; `part` picks the view and `at` (an item, heading group or section id) the view that holds it |
| GET, POST `/jobs/{id}/accept/{equations\|figures}?view=` | review | "Accept many": the list of what would be accepted, one page at a time, and the write that accepts the page (`ids`; 409 and nothing accepted when one of them changed since; one Undo). With nothing to accept it names the next step |
| GET, POST `/jobs/{id}/symbols?view=` | review | The Symbols screen ("Symbols in handwritten equations"): write one symbol as another of its family in every handwritten equation still waiting, except the places left unchecked; one write. 422 when no symbol, or one outside the family, is chosen |
| POST `/jobs/{id}/review/{element_id}` | review | One decision: `accept`, `edit`, `edit_anyway`, `save` or `reject` (a table's `change` is `cell`, `headers`, `use_local` or `not_a_table`; `describe` gives a kept picture its words; `reread` reads a waiting equation's picture again and replaces its proposal, and an empty read leaves the day's count as it was; `not_equation` gives a waiting equation's glyphs back to the text with the function the pipeline uses, `pipeline/not_equation.py`, refused for a table's cell or an equation with no text from the PDF). A heading group's key (`hg-p1-e7`) decides every heading of the group still waiting, with `scope=all` every one. A same-place group's key (`sg-p1-e7`) takes `accept`, and `other_reading` when its formulas are all unsure of the same symbols: each gets the other reading as an edit. `view` says which view to go back to, `version` the review version the page was drawn at ("Stale tabs") |
| POST `/jobs/{id}/review/{element_id}/check` | review | The checks a save would run, on the LaTeX being typed; nothing stored; 204 when signed out |
| POST `/jobs/{id}/undo` | review | Undo the job's last review write, from the page that write drew |
| GET `/jobs/{id}/pages/{n}.png`, `/regions/{element_id}.png`, `/pages/{n}/region.png` | review | A page, an item with the page round it, a region cut as it would be added ("Page images"); 404 for a region that is not one |
| POST `/jobs/{id}/edit/{element_id}`, `/pages/{n}/add`, `/pages/{n}/omit`, `/pages/{n}/restore` | review | "The page tools". Adding is rate limited (`edit_region`, and `reread` for an equation) and under the job's and the day's spend caps. `omit` with `after=review` goes on to the next decision |
| POST `/jobs/{id}/tables/accept-clean`, `/jobs/{id}/tables/{element_id}/read-cell` | review | "Rough edges" |

**Courses.** `/courses...` routes are the course owner's; "Courses and notation" and "Course grants" say what
they do. `POST /courses/{id}/documents` puts finished documents that are in no course into this one
(`notation.attach_documents`): their review and edit checks use its notation, but they are not converted
again, and when people have access to the course the page says they will see them.
`POST /courses/{id}/starter` adds the checked rows of the starter set (`notation.add_starter`).

**Administration and health**

| Method and path | Who | What |
|---|---|---|
| GET `/admin`, `/admin/reports` | admins | Sign-ups, the allowlist, blocked accounts, spend, the queue in the state table's labels, usage counts for each day and pseudonymous person; problem reports |
| POST `/admin/allowlist`, `/admin/users/block`, `/admin/linked-emails` and their opposites | admins | Adding makes a person `invited`; removing blocks them; blocking signs them out everywhere and stops their jobs (not oneself); a linked address lets an allowed instructor sign in with another Google address. Every POST says what happened, and never reports a success when no row changed |
| GET `/healthz` | anyone | `{"status": "ok"}` after a database ping, else 503 |
| GET `/healthz/ops` | anyone | `{"status": "ok"}`, or 503 `{"status": "stale"}`: the status word and nothing else. Stale means the daily backup (older than 26 h) or the hourly cron (older than 2 h) did not report to `ops_heartbeat` (`ops/heartbeat.py`), or the database holds `STORAGE_GLOBAL_MAX_MB` (`storage.database_bytes`) |
| GET `/admin/health` | admins | Which tasks are late, the stored megabytes against the limit and the sandbox probe, with the same status code |
| GET `/readyz` | anyone | `{"status": "ready", "checks": {"database", "worker", "model_provider"}}`, one word for each check, 503 `not_ready` if any is not ok (docs/operations.md, "Health, readiness and shutdown") |

Every `/jobs/*` route answers 404 for a job that does not exist or belongs to someone else, admins included,
so job ids can't be probed and admins never see documents; `/courses/*` does the same. The owner is told what
happened to a document that is gone: past its `retain_until` the page says it was deleted and after how long,
and once the purge has removed the row, the owner's own `uploaded` event still says the id was theirs. Anyone
else gets one plain page, so a revoked share, an expired document and an id that never existed read the same.
It is a 404 either way.

**The page frame.** `base.html` draws the header and, through `_footer.html`, the footer, which holds the one
list of footer links in three arrangements: public pages, signed-in pages, and sign-in pages. The mark
`aria-current="page"` comes from the path alone: `deps.current_section` maps it to a section
(`deps.SECTIONS`, the longest matching prefix), and a path in no section marks nothing. A route doesn't pass
it; a new page is added to `SECTIONS` when it belongs to a section the frame names. Below 40rem the
navigation is a `details` menu (`.nav-menu`), which `app.js` keeps open on wider windows.

## Sign-in, sessions and CSRF

- **Google.** Authlib's Starlette client with the discovery document
  `https://accounts.google.com/.well-known/openid-configuration` and scope
  `openid email profile`. In the Google Cloud console, add
  `${BASE_URL}/auth/callback` as an authorised redirect URI. The ID token's nonce is
  checked by Authlib; we also require `email_verified`. Access is by verified email, as
  before; the Google account (issuer `https://accounts.google.com`, its `sub`) is also
  recorded as an identity, with the address it signed in with, on the first sign-in after
  this release. From then on that address signs in only with that Google account: a sign-in
  whose `sub` differs (a deleted and re-created Google account, or a Workspace administrator
  who re-made the address) is refused with a short page and the log line
  `login_refused reason=subject_mismatch`. Each linked address ("Other Google accounts" below)
  keeps its own account; unlinking an address forgets its account. A person who had linked
  addresses before the address was kept can have an account recorded with none
  (`auth_identities.email` NULL): until that account signs in again, which records its address,
  any Google account not already theirs is refused the same way on all of their addresses.
  Unlinking one of the addresses forgets such accounts too. The check and the record are one
  transaction with the sign-in (`identities.claim_google`).
- **Microsoft (Entra ID)**, when `MS_CLIENT_ID`, `MS_CLIENT_SECRET` and
  `MS_ALLOWED_TENANTS` are all set (`web/microsoft.py`). The sign-in page and the landing
  page then offer "Sign in with your university account (Microsoft)" first and "Sign in
  with Google" second (the secondary button style); without them, Google only, as
  before. One multi-tenant app registration (deploy.md, "Microsoft sign-in app") at the authority
  `https://login.microsoftonline.com/organizations/v2.0` (work and school accounts),
  scope `openid profile email`, the authorisation code flow with state, nonce and PKCE
  (S256), the client secret sent in the token request's body, and `prompt=select_account`
  so someone signed in to Microsoft with the wrong account can pick another. Redirect URI:
  `${BASE_URL}/auth/microsoft/callback` (query response mode: the session cookie is
  SameSite=Lax, so a form-post answer would arrive without it). The discovery
  document's issuer is a template
  (`https://login.microsoftonline.com/{tenantid}/v2.0`) that no token matches as written,
  so we check the ID token ourselves instead of Authlib: an RS256 signature by the
  Microsoft key named by `kid` (the keys are fetched again, once, for an unknown `kid`,
  since Microsoft rotates them), `aud` equal to our client id, `tid` a directory id with
  `iss` exactly `https://login.microsoftonline.com/{tid}/v2.0` (and matching the key's
  own issuer template), the nonce this browser's sign-in started with, `exp`, `nbf` and
  `iat` with two minutes of clock skew, and finally `tid` in `MS_ALLOWED_TENANTS`. A
  token from another directory gets "Your organization is not set up for this beta",
  with the contact address and the directory id to pass on; a token that fails any other
  check gets "Sign-in did not finish". The logs get the reason code only
  (`login_refused` or `login_failed` with `reason`, `provider`), never a claim.
- **Identities and nOAuth** (`web/identities.py`, table `auth_identities`, unique on
  provider, issuer and subject). An email claim is only as good as the directory that
  issued it, and anyone can create a directory and put any address in it ("nOAuth"). So
  a Microsoft account is recognized by its identity: issuer (which names the tenant) and
  `sub`, with `tid` kept as `tenant`. The address in the token (the `email` claim,
  unless the optional claim `xms_edov` says its domain owner is not verified; else
  `preferred_username`, the sign-in name) is read only from allowed tenants, and used
  once: on the first sign-in, the identity is linked to the user with that address only
  if they are on the allowlist. Afterwards the identity alone decides, so a changed
  address, or one that is now someone else's, does not move it. Removal from the
  allowlist still ends access. Nothing is stored for people who are refused. With open
  sign-up an identity whose address has no account makes one (open tier) and is linked to it,
  so the address must be one the directory vouches for (`email` with `xms_edov` true; an
  absent or false claim, or only `preferred_username`, is refused with "Please sign in with
  Google"), and an identity may link only to an open-tier account that is not an admin: an
  invited person or an admin is reached by Google, or by an identity linked before sign-up
  opened. Without that the nOAuth caveat below would reach every address, not only the
  allowlisted ones. `MS_ALLOWED_TENANTS` stays the first control.
  Why `sub` and not `oid`: OpenID Connect promises that `iss` and `sub` together are a
  stable identifier that is never reassigned (Core 1.0, section 5.7), the same rule as
  for Google; and Microsoft's `sub` is pairwise per app registration, so a token minted
  for another app never matches. If the app registration is ever replaced (a new client
  id), every `sub` changes and people link again by email on their next sign-in, under
  the same rules. What the binding does not protect: an account that is already linked.
  A second Microsoft identity from an allowed tenant whose address is that user's (a
  reassigned or re-created university address, or a `mail` an administrator of an
  allowed directory set) is linked to the same user too, the way the re-registration
  case needs. Google is bound by `sub` per address (above). Refusing a second Microsoft
  identity (`login_refused reason=identity_conflict`), and an admin command to unlink an
  identity after a genuine re-registration, are not done for the beta: until then a person
  whose Google account was re-created is let in again by an admin removing their
  `auth_identities` row.
- **Other Google accounts for one instructor** (T3-10, `web/linked_emails.py`, table
  `linked_emails`). An instructor invited under a university address who can sign in with
  Google only as a personal one is linked by an admin (`/admin`, "Let an instructor sign in
  with another Google account", or `readablestem users link EMAIL OTHER` and `users unlink
  OTHER`). Signing in with the linked address, verified by Google as always, signs in the
  same user: same documents, courses and daily pages. Rules, each tested: the instructor
  must be on the allowlist and their own `is_allowed` decides on every request, so removing
  them ends the linked address too; a linked address is never another person's own address
  and belongs to one instructor (adding someone to the allowlist under an address that is
  linked to a different instructor is refused); at most five per instructor; removing a link
  ends the instructor's sessions everywhere (a session does not remember which address it
  came from); Google only (Microsoft signs in by directory identity). No new processor.
- **Allowlist.** `users.is_allowed`, managed with `readablestem users allow|deny|unblock|list`
  or on `/admin`. It is checked on every request, so removing or blocking someone ends their
  access at once. With `SIGNUP_MODE=allowlist` people who are not on it see a polite 403 page
  with `CONTACT_EMAIL`; no row is created for them. With `SIGNUP_MODE=open` they get an
  account instead ("Sign-up modes and access tiers").
- **Sessions.** Starlette `SessionMiddleware`: a signed cookie `readablestem_session`
  (`__Host-readablestem_session` in production), HttpOnly, SameSite=Lax, 7 days, Secure in
  production. The session is cleared and a new
  CSRF token issued at sign-in. It holds the user id, the user's session version, the
  CSRF token, one-time notices (never document content) and Authlib's sign-in state (the
  state, the nonce and, for Microsoft, the PKCE verifier; each works once).
- **Signing out.** The cookie is signed, not stored, so clearing it in one browser
  would leave any copy of it valid for its 7 days. Signing out therefore bumps
  `users.session_version`, and a session signed in with an older version no longer
  signs anyone in: signing out ends every session of the account (other browsers and
  copied cookies too). Removal from the allowlist bumps it as well, so old sessions stay
  ended if the person is allowed back. Sessions from before the column existed carry no
  version and count as version 0.
- **CSRF.** Every form that changes something carries a hidden `csrf_token`, compared in
  constant time with the session's. `tests/test_web_auth.py` lists every POST route and
  checks each refuses a forged token, so a new route cannot skip the check unnoticed.

## Forms: the one submit rule (`web/forms.py`, `templates/components/forms.html`, SW43)

A form that saves, adds, starts or deletes something is answered once, however often it is
sent: a double click, a tap on a slow phone, Back and send again, a retry by the browser.

- **The form.** `form(key, action, attrs)` (`components/forms.html`, imported `with context`)
  draws a POST form of the registry's form `key` (`web.forms.FORMS`: one row per form, with
  its busy label and whether it carries a request token). It writes the CSRF token
  and a **request token**, `secrets.token_urlsafe(24)`, minted for that drawing of the form.
  The upload reads its body itself, so its token also rides in the action's query string
  (`token_in_action`). `submit_button(label, busy)` draws a button with its own busy label
  (SW10's button macro takes it over).
- **The handler.** `@submit_once("key")`, under the route's decorator. The first request
  with a token runs the handler; the table row `request_tokens` (user, token, form key) is
  inserted in the first commit that writes, so it shares the action's transaction (an action
  that fails writes neither). When the handler has answered, the row keeps the outcome: the
  status, the redirect target and the one-time notices. An answer of 400 or more, or an
  error, removes the row, so the form can be sent again; a request that writes nothing keeps
  no row.
- **A repeat.** The same token from the same person again: the stored outcome is answered
  (its notices shown again) and nothing runs (`request_replayed` is logged with the form key
  only). A repeat that arrives while the first request is still running waits for it (in the
  process, a lock per token; across processes, the unique key on `(user_id, token)`) and gets
  the same answer; after 5 minutes it gets a 409 "Still saving" page that says nothing was
  done twice. A token is looked up for its own user only, so another person's token replays
  nothing: their request runs as their own.
- **Another token, same thing.** A second form drawn before the first click saved carries a
  new token. Where the thing is already as asked, the answer is the first click's, not an
  error: a review decision the item already has, made by the same reviewer, is "Already
  saved" (no write, no new version); Add course for a name the person already has opens that
  course; Add a symbol with the same meaning and note says the course already has it; removing
  a share that is gone, or Try again on a document that is waiting or converting, answers as
  the first click did; linking an address already linked to the same instructor says so.
- **Without a token** (the forms below that cannot carry one, and any request without the
  field, such as a script) the handler runs as it did before the rule.
- **Which forms.** Every POST form of a signed-in person is drawn by the macro and has a row
  in `FORMS`, except "Download the draft anyway" (`job_draft.html`): its answer is a file
  download, so the page does not change and a form blocked after one click would stay
  blocked. The delete forms of a document, an upload and a course are drawn twice, as the
  people forms are: the button asks (the answer is the question; nothing is written, so no
  row is kept; its own busy label says "Opening…") and the question's button deletes. The
  sign-in and sign-out forms (`signin.*`, `signout`) are in `FORMS` with `token=False`: the
  token is looked up with a signed-in user's id and these arrive without one, so the macro
  draws them with the busy label and the page's block on a second submit and no request
  token, and the server runs as before (the identity provider or the session
  answers a repeat). The live check of a typed value on the review screen
  (`hx-post` to `/jobs/{id}/review/{item}/check`) is not a form that changes anything and has
  no row.
- **Not CSRF.** The request token is not a CSRF token and replaces none: every route still
  checks `csrf_token` first (`require_csrf`; the upload checks it after the replay, which
  runs nothing).
- **In the browser** (`static/app.js`, "The one submit rule"): the pressed button gets
  `aria-busy="true"` and `aria-disabled="true"` (not `disabled`, which would drop it from
  the focus order and from the request), its busy label ("Saving…", from
  `web.forms.BUSY_LABELS`), and a polite live region says the same; a second click or Enter
  sends nothing. It is ready again when the page comes back from the browser's page cache
  and after an htmx request of the form itself. `controls.css` has the pressed and busy
  looks, also in forced colors, and moves nothing when reduced motion is asked for.
- **How long.** The rows go when the session ends (sign-out, a block or removal, an unlinked
  address), with the account (`erase_user`) and, at the latest, 7 days after they were made
  (`SESSION_MAX_AGE_S`, the hourly purge: `tokens_deleted`). Account deletion's own row is
  kept without a user, tied to the browser by a session marker, so a second click on Delete
  my account gets the Deleted page instead of an error; the purge removes it after 7 days.

## Sign-up modes and access tiers (`web/access.py`, `web/auth.py`, `web/routes/account.py`)

`SIGNUP_MODE` decides what happens to a verified sign-in that has no account.

| | `allowlist` (default) | `open` |
|---|---|---|
| No account yet | 403 "You are not on the beta list yet"; nothing is stored | The account is made (`users` row, allowed, tier `open`) and the person is signed in, unless the day's accounts are used up (503 "Sign-ups are full for today", nothing stored) |
| Account, `is_allowed` | Signed in | Signed in |
| Account, not allowed (removed or blocked) | The same 403 page as above | 403 "This account cannot be used"; never a new row |
| Pages that differ | Invitation wording | Open wording (`signup_open` in the templates: login, landing, privacy, terms, limits, not-allowed, org-not-set-up) |

Open sign-up is for Google (verified email) and Microsoft (an allowed tenant; the token is
checked as always, and the address must be one the directory vouches for: the `email` claim with
`xms_edov` true, never `preferred_username`; it may make an account or link to an open-tier account
that is not an admin, and an invited person or an admin gets "Please sign in with Google" unless
their identity was linked before sign-up opened). Making an account
takes, in this order: the per-address rule `signup` (5 new accounts an hour per address,
`web/abuse.py`, counted only when an account would be made), then one conditional UPDATE on
`signup_days` (`web/quota.py:try_take_signup`, at most `MAX_NEW_ACCOUNTS_PER_DAY` a UTC day),
then the `users` insert, all in one transaction; two first sign-ins of one address at once
make one account (the unique email; the second finds the row). A person whose address is
another account's linked Google address signs that account in and makes nothing.

**Tiers** (`users.access_tier`, migration `a6c2e9f4b713`). `invited`: added by an admin, the
command line or `ADMIN_EMAILS`; every account that existed before the migration. `open`: made
by sign-up. Allowlisting someone (admin page, `users allow`) makes them `invited`, which is how
an open-tier person gets the instructors' limits; blocking and unblocking keep the tier.
`is_allowed` alone decides whether anyone may sign in, in both tiers and both modes. Changing
`SIGNUP_MODE` back to `allowlist` stops new accounts only: open-tier accounts keep working
until an admin blocks them (to turn people away, block them, or set
`MAX_NEW_ACCOUNTS_PER_DAY=0` to stop new ones without touching the mode).

What the open tier changes, and where:

- **Pages.** `OPEN_TIER_DAILY_PAGE_QUOTA` instead of `PER_USER_DAILY_PAGE_QUOTA`
  (`access.page_quota`, read by `intake.store_job` in the job's own transaction, the page
  chooser and the upload pages). The refusal says "the N pages a new account can convert
  today".
- **Model reads from review.** `OPEN_TIER_DAILY_REREADS` a UTC day, counted in
  `quota_days.rereads` by one conditional UPDATE (`quota.try_consume_reread`) before the
  read starts, like pages, and given back (`quota.give_back_reread`) when the read comes back
  with nothing or is refused after it was counted (pages are not given back). Every model read
  from review (a region marked as an equation, a table cell read as math, "Ask the model to read it again" on an
  equation) goes through `reread.read_equation`, so one place counts them; adding a picture
  costs no model call and is not counted. Invited
  accounts have no allowance beyond the rate limits.
- **Spend.** Their documents' reservations also draw on the open pool
  (`OPEN_TIER_DAILY_SPEND_CAP_USD`, "Spend cap" below). When it is spent, new uploads of open-tier
  accounts are refused with "Conversions for new accounts are paused for today", the worker
  leaves their queued jobs waiting for the next day (it still claims invited people's), and
  invited people are not affected.

**Accounts delete themselves.** `/account` lists what is held and the limits; `/account/delete`
asks, and a POST with `confirm=yes` runs `ops.retention.erase_user` (the path of `readablestem
users delete`: every job counted first, review decisions, waiting files, courses and notation,
usage events, identities, linked addresses, daily counts, the row, and one
content-free line in `erasure_ledger`), clears the
session and goes to `/` with a notice. Usage events go with the account (they hold a pseudonymous
user id and no content, and are deleted with the user, as before); what remains is the content-free
daily totals. **Deleting is not a reset** (`web/tombstones.py`, table `deleted_accounts`): when an
account is erased, what it used today (pages, model reads, and whether it took one of the day's
places for new accounts) is kept under an HMAC of its address, for the rest of that UTC day. A person
who signs in again that day gets a new empty account (no documents) that starts with those pages and
reads already used, and takes no new place from `MAX_NEW_ACCOUNTS_PER_DAY` if the deleted account
already had one (an account from an earlier day takes one when it comes back, once). The records are
purged the next day (`ops.retention.purge_tombstones`). Without this one person could loop
delete and sign-up and drain the open spend pool and the day's places. `signup_days` itself is never
given back.

**The erasure ledger** (`erasure_ledger`: SHA-256 of the user id, `erased_at`; written by
`ops.retention.erase_user`, kept for ever, no foreign key) exists so that restoring a backup does
not resurrect an erased account. `readablestem ops replay-erasures [--ledger-csv FILE]` merges a
ledger exported from the database that was replaced, then runs `erase_user` for every user whose
hashed id is in the ledger (docs/operations.md, "Backups and restore"). User ids are random 128-bit
values, so the hash says nothing about who the person was.

**When the day's new accounts are used up** `quota.try_take_signup` logs `signup_cap_reached`
(WARNING, `code=daily_cap`, no person) for the first refusal of the UTC day only, decided by one
conditional UPDATE of `signup_days.cap_warned`, and `/admin` shows a notice until midnight UTC.

**Admins.** `/admin` shows accounts today against the limit, accounts by tier and blocked, each
person's tier, the open pool's spend, the 20 biggest spenders today and over all days kept by
pseudonym (`quota_days.spent_usd`), and a "Blocked accounts" table with Unblock. Block is
`auth.set_blocked(blocked=True)`: `set_allowed(allowed=False)`, so sessions end, queued and
running jobs fail with `access_removed`, and admin rights are lost (not given back by
unblocking). An admin cannot block themselves. With thousands of accounts the page lists the
newest 300 of each table, and a "Block by email" form (the same `POST /admin/users/block`, which asks first) reaches
any account, listed or not.

Pages and `ops launch-check`: the public pages that carry invitation wording render it only
when `signup_open` is false; the check fails a public template that has the words and does not
mention `signup_open`, and, with `SIGNUP_MODE=open`, a privacy notice that does not say that
the first sign-in makes an account and how to delete it (`ops/launch.py`).

## Uploads and limits

`POST /jobs` checks, in order:

1. the daily spend cap: if not even the largest single model call the pipeline makes
   fits under `DAILY_SPEND_CAP_USD` today (`spend.largest_reservation_usd`, priced by `models/pricing.py`:
   a display equation on the main model), a friendly 503 page ("Conversions are paused
   for today"). A smaller threshold admitted uploads that could convert nothing;
1a. the wait a refusal states (`quota.retry_after`, `Wait`): every refusal that tells a person to come back builds its
   sentence ("Try again at midnight UTC", "in about 5 minutes") and its `Retry-After` header from the same number
   (`Wait.words`, `Wait.header`). The daily ones (the page quota, the daily spend cap, sign-ups full) are the seconds to the
   next midnight UTC, the time `quota.next_day_start` resets at; the rate limiter's are its own wait; the fixed pauses (storage
   full, busy) are named constants. Refusals that give no time carry a plain `Retry-After` only.
1b. stored bytes (`web/storage.py`): while the database holds `STORAGE_GLOBAL_MAX_MB` (`storage.database_bytes`) a plain 503 page ("Uploads are paused while storage catches up", `Retry-After` an hour) is answered before the body is read; and per file, in the job's transaction with the person's row locked, an upload that would take the person over `STORAGE_PER_USER_MB` (`STORAGE_OPEN_TIER_MB` for open-tier accounts) is refused with 413 and says how much they store and to delete documents (`storage_user`); a body whose Content-Length is already more than they may still store (less 64 KB for the form's fields) is refused the same way before any of it is read (`routes.jobs._storage_refusal`, which cannot name the file); a large file kept for its pages and the parts cut from it are held to the same cap, and the parts page keeps the file when a part is refused;
2. uploads in progress: one per user, and the bytes they declare (the largest body for one that
   declares none) at most three of the largest together, 300 MB, counted until each is answered
   (`uploads.UploadGate`). Uploads of up to a quarter of the largest have that much room more, 25 MB together,
   so a few people with the largest files do not keep the ordinary ones out. When the room is used up,
   bodies that will not be whole within 5 minutes (Railway ends them then), by their pace since they began
   and by their pace in the last 10 to 20 s, are ended if that makes the room (`stalled`, 400). None is judged
   in its first 10 s, and the next uploads wait up to 12 s for the room, the smallest first. A browser shows
   such an answer only once it has sent the whole file (Chromium, HTTP/1.1 and HTTP/2, 2026-12-27). A body that brings
   nothing for 30 s is ended in any case, so a person whose line was lost can try again. A whole body then waits up
   to 60 s for one of `MAX_CONCURRENT_UPLOADS` (3) places to be checked and stored in. An upload costs
   its size while it arrives and about three times that while it is stored, so uploads keep to at most
   about 925 MB (near 100 MB for ordinary files) however many
   requests arrive at once (docs/deploy-railway.md, "Memory, CPU and request size"). A place that
   is free may be lent to a file of an upload in progress (`UploadGate.lend`), but one
   place stays free: at most one file in the process is checked before its turn, so the next person's
   upload does not wait for it. A loan never turns an upload away, but no more than three files are
   checked at once, so a third person's upload that comes meanwhile may wait for one check to end. Over the
   limit: a 503
   (busy) or 429 (your own upload is still in progress) page with `Retry-After`, before
   the body is read;
3. size: a declared `Content-Length` over the limit is refused before reading, and the
   body is counted while it streams in, so an endless upload is cut off just past
   `MAX_LARGE_UPLOAD_MB` (413), files together; a file over `MAX_UPLOAD_MB` is kept for
   choosing its pages ("Large files in parts"). The files stay in memory; they never touch the
   server's disk;
4. the CSRF token;
5. Word and PowerPoint (T3-30): a file that is not a PDF but is a ZIP or an old Office
   container goes to `web/office_convert.py` first, in a child process, and the PDF that
   comes back is what the next step sees (below, "Word and PowerPoint files");
5b. the PDF: magic bytes (`%PDF-` in the first 1024 bytes, else 415), then opened in a
   child process (`python -m readablestem.web.pdf_probe`; the server keeps one started, see "The
   child that waits" below) with a 30 s timeout. A crash or
   hang in MuPDF *while opening the file and counting pages* kills the child, not the
   server. A file whose check, or whose cutting into parts, is stopped at its time limit is
   `too_slow`, never `unreadable`: nothing is known to be wrong with it. Password-protected,
   unreadable or empty files and more than `MAX_PAGES_PER_JOB` pages are refused (422); a
   file that only opens after MuPDF
   repairs it and then has no pages (a download that did not finish) is `damaged`, not
   "no pages"; and so are refused, before any quota is spent:
   a page larger than 5000 pt on a side (`page_too_large`; MuPDF accepts page boxes far
   past the PDF maximum, and the conversion's crash probe renders whole pages, about
   1 GB for an 18000 pt page), a PDF with an embedded picture of more than 100 million
   pixels (`image_too_large`; read from the picture's header, never decoded; docs/security.md,
   "Pixel budget"), a PDF with a page whose drawing instructions inflate past 32 MiB, or a
   document past 128 MiB (`content_too_large`; counted through decoders that stop at the
   budget, before anything parses a page; docs/security.md, "Content budget"), a PDF
   whose every page is handwritten or scanned (`pipeline.page_type.probe_pages`: `handwritten` with a hidden recognition layer,
   `handwritten_no_text` without one, `scanned` with no text, `scanned_ocr` with a hidden
   OCR layer; text nobody sees never counts; each message says what the PDF is, that its
   hidden text is not used, that nothing was taken from the daily pages, and to upload a
   typed version: never "run OCR", which makes exactly these files) and one whose every
   page is blank (`no_content`). A page the probe cannot be sure of (a full-page picture
   with a short title and no hidden layer, which may be a slide; ink beyond the
   probe's allowance of path items) never refuses the upload: the conversion keeps it as a picture with
   a decision (docs/layout.md "Hidden text and page types"). The child caps its own address space at 768 MB.
   One child does all of it for a file: it gives back the bytes to store first and loads
   the pages after (docs/security.md, `structure_move`). The conversion
   runs in a child process of its own too; see "Limits of the worker" below;
6. the page quota: one conditional `UPDATE quota_days SET pages = pages + n WHERE ... AND
   pages + n <= quota`, in the same transaction as the job insert (if over: 429 and the
   upload page again, naming the file, its pages and the pages left today). The quota is
   the person's tier's (`PER_USER_DAILY_PAGE_QUOTA` for invited people,
   `OPEN_TIER_DAILY_PAGE_QUOTA` for open-tier accounts, whose message says "the N pages a new
   account can convert today"). A file that is only scans or handwriting never gets here
   without the box: it is held (`_hold_only_images`, below) or, where it cannot be, refused
   without counting a page; when the probe could not tell inside its allowance, the file
   becomes a job and the conversion's first step fails it with the same words, and its pages
   come back the same day, in the transaction that marks the job failed (`quota.give_back_pages`,
   `worker.Worker._finish_failed`). It still counts for the per-person upload rule
   (`upload_user`) and no "Try again" is offered, so it cannot be repeated without bound. Every
   other failed job keeps its pages. Before all of this, an upload is refused (503) while the
   day's spend cap is used up or, for an open-tier account, while its pool is.

Validation errors re-show the upload page with an error summary linked to the file input.
For a refused handwritten or scanned PDF the summary's link is the message's first
sentence ("notes.pdf is handwritten, so this tool cannot convert it."), and the field
says the rest once: why, that no pages were taken, and what to upload instead
(`routes/jobs.py upload_error_summary`).
Every message names the file and the numbers it is about ("chapter2.pdf has 59 pages;
the limit is 100 per upload"); the file name is shown to its owner only, never logged.
With JavaScript, `app.js` checks the chosen file's size and type as soon as it is chosen
(the same field error, in a polite live region) and refuses to send a wrong one; while a
good one is sent it says "Uploading notes.pdf. Keep this tab open." and a second click
does nothing. The server checks everything again.

### Scanned and handwritten pages on request (ADR 0007, `FEATURE_IMAGE_PAGES`)

With the flag on, the upload form has a checkbox, "Convert scanned or handwritten pages", beside the
exam box. It is the owner's
choice for that upload (`Job.image_pages`, and `PendingUpload.image_pages` for a large file, applied
to each of its parts that has such pages); the flag only offers it.

- **The probe.** With the flag on, every upload is counted (`pdf_probe MAX_PAGES count`, or
  `image_pages` when the box is checked, which also lets a PDF of scans or handwriting through):
  `page_type.probe_pages` makes one pass over the pages for the refusal and the count, by kind
  (`page_type.ImagePageCount`: scanned, handwritten, unread pages of ink or drawings, and
  `unanalysed` pages whose ink the guard did not analyze, which makes the count "at least").
  The ink analysis is bounded by work, not by a clock: the whole document has an allowance of
  50,000 path items (`page_type.PROBE_MAX_ITEMS`, spent through `InkBudget.take`; a page of dense
  handwriting has about 35,000), and a clock of 20 s (`PROBE_GUARD_S`) only guards against a hang,
  so the same file gets the same answer on a slow machine and a fast one. Notes of many dense
  pages made the request take 4 to 8 s with an allowance of 1,000,000; with 50,000 they take
  1.3 to 4.3 s (20 pages of 6 MB, 100 pages of 30 MB, measured 2026-11-18), as long as the text
  pass and the drawings of the pages analyzed take. Once the allowance is spent the drawings of
  the pages after it are not read (`page_type._probe_ink`): reading them cost more than the
  analysis. A page past the allowance is not refused; with less than a line of text it still
  counts as an unread page of ink, so the count and the choice for a file of mostly handwriting
  stay, while the split between handwritten and unread and the refusal of a document that is only
  handwriting wait for the conversion (`worker.result_outcome`, same words, and the pages come
  back: `worker.Worker._finish_failed`, docs below, "page quota"). The text pass, about 14 ms a
  page of a dense file, is the rest of the time.
  The kinds are those of `page_type.image_kind`, the one predicate that also picks the pages the
  image page pass reads (`image_page.kept_reads`), so the count and the reading agree. Typed pages
  are told from their text alone, so only a page that is not clearly typed pays for the ink
  analysis (a page whose text covers little of it, under 12 %, pays too, as a watermark or a page
  number can lie over vector handwriting); the text pass over typed pages of a long file costs
  about 26 ms a page. The count is an estimate: a page whose picture is the template's background
  is counted by the probe and found typed by layout. A file with none is not refused and not
  changed: the request does not apply, and the job is made as if the box were not checked. Without
  the box a PDF of only scans or handwriting is held, as a large file is (`web.pending`,
  `routes/jobs._hold_only_images`: the probe is run again accepting such pages, for their count
  and the bytes stored, with the count and the probe's refusal code in `scans_json`), and its page
  (`/uploads/<id>`) offers one button that converts the file with those pages read: the file is
  never asked for again, and nothing is converted or counted until the button (its pages count
  then, as for any upload). Where it cannot be held (a revised version, over the limits for one
  document, the room for waiting files full), it is refused as before, and the message
  (`upload_error_message`) says to upload it again with the box checked.
- **Said at upload.** A file with such pages and the box not checked is queued with them kept as
  pictures, and the answer says how many pages are scans or handwriting, that they stay pictures
  marked "Not converted" unless asked for, and what reading them would cost
  (`outcome.image_pages_offer`: pages times `IMAGE_PAGES_USD_PER_PAGE`, at most
  `IMAGE_PAGES_MAX_USD_PER_JOB`, `Settings.image_pages_estimate`, the same figure the job's cap
  uses). The cost is worded once, by `outcome.image_pages_cost`, as "up to" (both settings are
  spend limits, not prices: a job that reaches the per-job one stops reading and keeps the rest as
  pictures), and the same sentence is in the checkbox's hint (`aria-describedby`), the refusal of
  a PDF of only scans, the stopped job's message, the offer above and `/limits`. With the count
  of such pages in the file it is the estimate for the file; without it, the per-page and
  per-document limits. A file whose count is "at least" gets the limits, not an estimate. A single file's answer is a notice on its job page; a batch's is a line under the
  document's row (`Placed.scans`, kept with the answer in `upload_result`). The finished job's
  "pages kept as pictures" note says the same from the stored page records
  (`outcome.image_pages_in`, the same count function) to its owner, with one button, "Convert the remaining pages" (`states.read_pages_step`,
  `POST /jobs/<id>/read-pages`, `retry.read_pages`): the same job, with the
  file it was uploaded with, goes back in the queue with the box checked, as "Convert it again"
  does. It counts none of the day's pages: pages are counted when a file is uploaded, and the file
  is not uploaded again (the rule "Try again" and "Convert it again" follow, `web.quota`). Its spend
  is bounded as a re-run's: the caps count from what the job had spent (`Job.cap_base_usd`), with
  the larger cap of a job that reads such pages, and the daily cap and open pool hold. The
  decisions made are kept (the job inherits from its own result), and once asked the job has the
  box checked, so the offer is gone. The same step, there called "Read the pages", is offered for a
  document that stopped because every page is scanned or handwritten (one whose probe could not
  tell within its allowance, `states.stopped_for_scans`), in place of "Upload it again with the box
  checked"; such a job gave its pages back when it stopped, so they count again, as "Convert it"
  after a cancel does. A review card's reason for a page kept as a picture names the button where
  the box is offered (`messages.READ_PAGES_ROUTE`). A large file kept for choosing its pages says
  nothing at upload; each part's job page does when it is done.
- **Quota.** Pages count against the daily quota as for any document (`intake.store_job`),
  open-tier accounts included.
- **Spend.** A job that asked has the dollar cap `max(MAX_USD_PER_JOB limited by MAX_USD_PER_PAGE,
  min(IMAGE_PAGES_MAX_USD_PER_JOB, pages x IMAGE_PAGES_USD_PER_PAGE))` (`worker.job_caps`, also
  used for re-reads), since the main model reads a page for $0.10 to $0.13 against $0.02 for a typed
  one. Every call still reserves its worst case against the daily cap and, for an open-tier account,
  the open pool (`OPEN_TIER_DAILY_SPEND_CAP_USD`), so the pool bounds the cost whatever the job's cap;
  `ops.limits.largest_reservation_usd` counts a page read when the feature is offered.
- **The run.** `notation.conversion_options` gives the converter `image_pages` from the job, never
  from the flag: a job that did not ask never has its scans read, whatever the server offers.

### Word and PowerPoint files (`web/office_convert.py`, T3-30)

A `.docx` or `.pptx` is the best source an instructor has: the headings and the picture
descriptions they wrote are in it. The upload form takes them where LibreOffice is
installed (the Writer component for Word, Impress for PowerPoint; the form and the
messages say which). Every page that says what becomes a PDF first (the upload form's details,
/limits, the guides, the privacy notice, and the launch check that reads the notice) names only
the kinds installed, from one function (`office_convert.office_context`): an installation with
Writer and no Impress never mentions PowerPoint there. The kind is decided by the file's
parts, never by its name or media type: a Word file called `notes.pdf` is converted, a PDF
called `notes.docx` is a PDF.

**A file it does not take is told what to do instead** (ux-instructor row 20). One table in
`office_convert` (`_NEXT_STEPS`) gives the step for each extension the installation does not
take: a `.doc`, `.rtf` or `.odt` is saved from Word as a `.docx` (where Word files are taken) or
a PDF; slides (`.ppt`, `.pptx`, `.odp`) are saved from PowerPoint as a `.pptx` (where taken) or a
PDF; plain text is printed to a PDF; pictures are put in one PDF, and where scanned pages are
read on request the step says to check "Convert scanned or handwritten pages". The server's
refusal (`AcceptedTypes.step_for`) and the upload field's own check (`static/app.js`, from the
field's `data-next-steps`) read the same table; any other file gets the general note.

The conversion is a child process like the PDF probe: `python -m
readablestem.web.office_convert SOFFICE TIMEOUT`, file on stdin, a JSON line and then the
PDF on stdout; a minimal environment (`core/childenv.py`); its own address-space cap; one
at a time per instance (a second waits five seconds and is told to try again, 503). Before
LibreOffice sees the file the child refuses, with a category: a ZIP that is damaged,
encrypted, has more than 3000 entries or more than 500 MB unpacked (one entry at most 250 MB) (`office_unsafe`); one
that is not exactly one Word document or one presentation (`office_unsupported`); an old
binary `.doc` or `.ppt` or a password-protected file (`office_old_or_locked`); macros
(`vbaProject.bin`, macro-enabled content types); a DOCTYPE or ENTITY declaration or UTF-16
in any XML part; and any relationship that points outside the file except an ordinary
hyperlink. The last one matters: **LibreOffice fetches the address of a linked picture
when it converts** (tested: it connects), so linked pictures, linked objects, templates and
sub-documents are refused. LibreOffice then runs headless in its own session with a
private profile in a private temporary directory (removed in a `finally`; the container's
file system is not kept across restarts), macros off, links never updated, an unreachable proxy set for
every protocol (a second line behind the check, also tested), `RLIMIT_AS` 2 GiB, a CPU
limit, an output size limit and 256 open files, and its whole process group is killed at
`OFFICE_TIMEOUT_S`. The web process takes at most 104 MB from that child (4 MB from the one that only
checks a Word file). It makes a **tagged** PDF (`UseTaggedPDF`), so the headings and alt
text of T2-18 (`pipeline/tagged.py`) apply as for a PDF exported from Word. The PDF is then
probed and limited like any upload (pages, size, scanned or blank), stored as the job's
upload, and converted as usual; the Word file itself is not kept, and the daily pages
counted are the PDF's. A page count from LibreOffice can differ from Word's. Measured on
the development box: a one-page Word file converts in under a second; with the model, a
one-page file with a Word equation took 5.5 s and $0.014 on Claude.

**The census (WS18.13).** The child's preflight returns what it counted in the file, as
`office_convert.Census` (counts only, no text), in the header line it sends back; the upload route
stores it on the job (`jobs.office_json`; `pending_uploads.office_json` for a large file kept for
its parts, which hands it to each part) and the CLI uses it too. It counts with an expat target
that builds no tree, on the parts the preflight already read, under the same size limits and
defusedxml parser; a part that is not well formed gives partial counts. What it holds, and what
each count is for: `tracked_insertions` and `tracked_deletions` (Word: `w:ins` and `w:del`, outside
`mc:Fallback`) make the *required* notice `office_tracked_changes` (count = both), so a Word file
with open changes is `look_first` ("Job states") until a person has looked; `speaker_notes` (slides whose notes hold text),
`hidden_slides` and `comments` make *optional* notices (`office_speaker_notes`,
`office_hidden_slides`, `office_comments`, listed in `#worth-checking`), because the PDF export leaves each
of them out; `typed_equations` (OMML equations, Word and PowerPoint) is a sentence of the job page's `#results` (they are read as pictures of the PDF page, like any equation in a PDF).
Counted and left out because no sentence needs them (rule 12): hidden runs, fields, text boxes,
headers and footers, footnotes, tables, pictures. The notices are added to the result when the
worker stores it (`web/office_census.py`), so "Try again" does not list them twice.

Not done: Word fields are not evaluated (an `INCLUDETEXT` field did not read the local file
it names, tested); no PowerPoint conversion could be run on the development box (Impress is
not installed there), so that path is covered by the file checks and a stand-in only.
`readablestem convert FILE.docx` takes Word and PowerPoint files too.

One box, off by default and always in view under the file field (it changes what students
get, so it is not folded away): "Exam or quiz: describe figures without giving answers"
(`exam`). It is stored as `jobs.exam_mode` and the worker passes it to the conversion as
`ConversionOptions.exam_mode` (`web/notation.conversion_options`, which also carries the
course notation; with neither, the run uses the settings' flags as before). The options are in
force for every step of the run (`pipeline/options.py`), so each step that describes content can
read the fact. Figure descriptions say what is shown and never the result
(`pipeline/figure_step.py`); the page-image reader's figure descriptions do not read it yet (the
prompt `image_page.md` has no exam wording, and a changed prompt is a changed request).

The choice is said where the document is handled, in one set of words (`web/exam.py`, the Jinja
global `exam_words`): the job page (`_job_exam.html`, with a link for the owner of a finished document that opens the
revised-upload form with the box ready; not for a Word or LaTeX source, which has no figures described
from a picture), a mark
on the row of the documents list and of an upload's batch page, the review header, the review
record and its CSV, and the job page a reviewer opens from a share. The student's page, files and
Listen text never say it. Changing the choice is a revised upload (the file again, decisions
carried over); a change in place that re-describes only the description steps is not built.

The box is never checked for the person, but the page can suggest it from a name
(`web/exam.py` `word_in`, `NAME_WORDS`: exam, quiz and midterm, in the plural too, as whole
words in any case; a digit, `_`, `-`, `.` or a camel-case join breaks a word, so "Midterm2" and
"quiz-03" count and "Examples" does not). "Final" and "test" are left out on purpose:
`..._FINAL.pdf` is a final draft and "test" is a draft label; "final exam" is caught by "exam".
Homework, worksheets and problem sets are not read as exams. With JavaScript, when the box is not
checked and a chosen file's name holds one of the words, `static/app.js` writes one line into the
polite region `#exam-hint` under the box; it goes when the box is checked or the files change, and it
never checks the box or moves focus. The words and the sentence reach the script as data
attributes of the box. The server cannot see a file name before the upload, so without
JavaScript nothing changes there. After the conversion, the job page of a finished document that
was not converted as an exam, and whose title or file name holds one of the words, adds one line
(`_job_exam.html`, `#job-exam-hint`) with the word and, for the owner, the same link. It is computed from the title and file name when the page is rendered and
stored nowhere; it blocks nothing and changes no count, and no prompt reads it. The student's
page and files never say it.

**The form's shape** (`_upload_form.html`): the file field with its facts, the exam box, who receives the
file (`_vendor_line.html`), one fold and the button. The fold, `#upload-options`, says the current choices
in its summary (`#options-state`), written by the template and rewritten by `static/app.js` as they change.
It holds the course, the language, and scanned and handwritten pages when offered; how long to keep the
file (`#keep-choices`); the file types and daily limits; and "Main file of a LaTeX zip" when LaTeX source
is on. It opens by itself when it holds an error or a choice that is not the default. The language is "Detect it" unless
chosen (`Job.language`, `PendingUpload.language`, handed to the converter as `ConversionOptions.language`,
which is not part of a step's key). While uploads are closed for the day (the spend cap, the open pool, the
account's own share or its pages) a notice with the time they open stands in place of the form. When an
upload is refused, the form comes back before the documents list with every choice kept
(`routes/jobs.form_values`; only the file has to be chosen again), the error summary takes focus, as on
every form, and its link goes to the file chooser (to the scan box for a scan refusal, which is the step to
take), and the message says what is unavailable and offers the PDF route.

Two separate boxes, both off by default (T1-8, `web/retention.py`): "Keep for 7 days"
(`keep`; deleted 7 days after the last activity) and "Also let ReadableSTEM look at the results (30 days)" (`share`; implies
keeping). They set `jobs.retention_mode`: `day` (neither), `week` or `dev`; `dev` is also
`jobs.opt_in_retention`, which `ops.export` reads, so only `dev` jobs can be looked at.
The Account page has "Keep new documents for 7 days by default" (`users.keep_week_default`,
`POST /account/keep-default`): when it is on, the `keep` box starts checked; each upload still
decides. The upload form links to that setting beside the box. The job page says when the document will be
deleted once (`_job_retention.html`, in `#settings`, or at the top in its last hours: the real date, that the time runs
from the owner's last work, that what the owner does restarts it and what people the
document is shared with do does not, `retention.restart_clock` / `restart_owner_clock`),
with "Keep for 7 days" (the same `POST /jobs/{id}/keep`) and
the day it would then be deleted (`retention.keep_offer`: not offered for a `dev` job or when
the document is already kept that long). "Keep for 7 days" is the one wording on the upload
form, the job page, the Account page, the notices and the privacy page.
`retain_until` is a full window from upload: `RETENTION_HOURS`, 7 days, or
`OPT_IN_RETENTION_DAYS`. For `day` and `week` jobs the window restarts on activity (a
review write, a language, title or contact change, a download), never earlier than it
was; `dev` keeps its 30 days from upload. "Keep for 7 days" on the job page
(`POST /jobs/{id}/keep`) makes a `day` job a `week` job and starts its seven days now. The
purge knows only `retain_until` (`ops.retention.purge_expired`), so it honours all of
this unchanged. The privacy page's three lines are the beta wording.

When today's budget is spent, the upload form is replaced by a notice saying when
uploads open again (the next midnight UTC, shown in the reader's time), instead of a form
that would send the whole file to be refused (UX review MF20). The same goes for a
person's daily page limit once no page is left ("You have converted all the pages you can
today. Uploads open again at ..."); before that, the hint under the file field says how
many pages are left and when the count starts again. A new account is told first about how many
pages what is left of its own share of today's money pays for (`deps.pages_covered`), since that
runs out long before its page limit: under the file field, on the page chooser and on the Account
page. When it covers fewer pages than a document, a batch or the chosen parts have left to read,
the job, batch or chooser page says so before it runs out (`quota.part_read_today`).

### Word files read from the file (`FEATURE_WORD_SOURCE`, WS18.14 and WS18.15)

Off by default. With the switch on, a `.docx` upload is not turned into a PDF: its own structure
is read (`source/docx_reader.py`) and goes through the source path that LaTeX uses (the envelope
kind `docx`, `source.convert`, origin `docx`). The route (`routes/jobs._place_word`) runs the
Word gate in a child process (`uploads.check_word_isolated`, `office_convert --check`), and falls
back to the PDF route above for anything it does not take: a revision, a file the gate refuses
(the PDF route has its own gate and says why), a file over the pages one job takes (only the PDF
route splits a long file into parts), a file that is not a Word document, and a server with no
pandoc or no passing sandbox probe (the same condition as LaTeX source).

- **Gate** (`source/docx_package.check`): the Office preflight (`office_convert.preflight`) and
  more: a member name with `..`, an absolute path, a backslash or a drive letter, a name twice,
  a folder with a size, an unpacked part over 80 MB (20 MB for the small parts), a ratio over 400
  above 4 MB, and an XML nesting over 300 deep. Refusals use the Office codes (`office_unsafe`,
  `office_unsupported`). A file in Strict Open XML (the `purl.oclc.org` namespace, which pandoc
  cannot read, 3.1 and 3.7 alike) is `office_unsupported` here, so the route leaves it to the
  PDF route.
- **Working copy** (`docx_package.prepare`): pandoc is not given the upload. It is given a new
  package of the parts it needs (document, footnotes, endnotes, styles, numbering), with the
  relationships filtered to styles, numbering, notes, hyperlinks and pictures; each picture
  replaced by a 1x1 PNG of the same name (the reader takes the real picture from the upload
  later); no embeddings, macros, headers, footers, comments, settings or themes. External
  targets (`TargetMode="External"` pictures, templates, OLE) are never copied, so nothing is
  fetched. Hidden runs and paragraphs are taken out here, a simple field (`w:fldSimple`: page
  number, reference, merge field) is written as its runs (pandoc drops its result), a carriage
  return is written as a line break (pandoc reads it as nothing), and each table's style id is
  replaced by a mark that carries whether the author marked a header row (pandoc 3.1, the
  Dockerfile's pin, does not give the style id back; the reader then goes by the file's own list
  of marks when it lines up with the tables of the tree).
- **pandoc step** (`source/pandoc.py`): one sandboxed run (`--sandbox`, no network, the working
  copy read-only, output to the JSON tree, a heap cap), under the lock LaTeXML uses
  (`source.convert.GATE_NAME`), with limits of its own (pandoc needs 2 GB of address space and
  six tasks, which LaTeXML's limits do not give it).
- **What the reader takes from the file** (`docx_reader.read`): headings, lists with levels and
  start numbers, tables with spans and a header row only when the author marked one (an unmarked
  first row is a proposal with a check), pictures with the author's alt text (accepted without
  a model; a picture without text goes to the figure step), footnotes (in the text, as a note),
  links, super- and subscripts, bold, italic, fixed-pitch and highlighted words as runs
  (docs/output.md "From a Word or LaTeX source"), the title style, captions, and every equation typed in Word
  (`m:oMath`): pandoc writes LaTeX, which goes through `read_latex`, `check_latex` and
  `safe_latex_to_mathml` and then to the same fix a LaTeX equation gets. One that cannot be
  converted is shown as its LaTeX and is a required decision (the equation element is listed
  as not converted, and the job stays "Ready"); where a formula stands makes no difference, as in a
  LaTeX source (below).
- **Where pandoc is wrong or silent**: hidden text (printed by pandoc) is removed in the working
  copy and counted (`word_hidden_text`); the language of a run (dropped by pandoc) is read from
  `w:lang`, the document language is the most common one; headers and footers (dropped) are
  counted (`word_headers_footers`, optional); color (dropped) is counted from the file's runs
  (`colour_used`, optional); a fixed-pitch font (dropped) makes a run
  "Verbatim Char". Whether words are hidden, struck or in a fixed-pitch font is the run's own
  setting, else its character style's, else its paragraph style's (not for the font), each through
  the styles it is based on; the file's font table says which fonts are fixed-pitch, and the
  font's name only where the table does not (`docx_package._Styles`); a default table style (read as a header row by
  pandoc) is told from a marked header row; SmartArt, charts and embedded objects (silent) are
  counted as the required notice `word_objects`; the Title style, which pandoc moves to its
  metadata (with Subtitle, Author, Date and Abstract), is the title and a level 1 heading, the
  others paragraphs before the body; a title in the document properties is not read.
  Right-to-left paragraphs are read in logical order and counted (`word_rtl_text`, optional): no
  direction is kept. A table of contents is left out and made again from the headings. Comments
  are dropped (the census notice says so). Text in text boxes is read only when pandoc finds it
  in the flow (a drawing box with its fallback once; a lone old-style box is not) and is
  otherwise counted by the coverage rule: every word of the file is in pandoc's tree or counted as
  `source_unread` (a required notice) so nothing is left out without a number. Tracked changes
  are read as accepted, and say so (`word_tracked_changes`, required).
- **Tables and equations in the reading.** A table with no header marking (no repeated header
  row, no first-row flag) is the choice a PDF table with no header has: `table.headers`
  `no_headers`, required, with the first row, the first column, both, or "not a table", and no
  Accept; no model is asked (`ltx_reader.headers_to_choose`, which a LaTeX source's table gets
  too). A table too large for a grid (over 300 rows, 60 columns or 5,000 cells; one rule
  for both kinds of source) is its caption and a list, one
  item for each row; a formula in it is an equation element of the item, read and checked like
  any other, and the table is the required notice `word_table_flattened`. A failed equation is
  counted in `Report.math_failed` and is a required decision where it is shown; the reading's
  `errors` count is the LaTeX reader's alone (its `source_error` notice).
- **Pages.** A source has none: its elements' page is 0, so the review list names no page for
  an item (`ReviewItem.page` 0) and offers no page filter, and a link or a record row names the
  part, not a page.
- **What is stored.** The file as uploaded, wrapped in the envelope (`source/envelope.py`, kind
  `docx`, media type `application/x-readablestem-docx`), as the job's `upload` row of `blobs`: the
  same row, counted in the person's stored bytes and deleted with the document (`delete_jobs`,
  the expiry purge and the deletion of the account) as the PDF of any other job. No PDF is made, so
  no second copy exists. A Word file the reader does not take goes the PDF route above, where the
  Word file is not kept and the PDF is. The privacy notice, "Delete this document" and the upload
  form say which, from `AppContext.word_source_on` (the flag, pandoc and a passing sandbox).
- **What it changes** (the switch on, against off): no LibreOffice conversion and no PDF are
  made for a `.docx` the reader takes; the document has no page images and its original is its
  own text (as a LaTeX source); the pages counted are one per 3,000 characters of the file's text
  or one per picture, whichever is larger (a PDF's real pages differ); typed equations cost no
  model call and are not read from a picture; the job page says the file was read from the
  Word file itself. A file the reader cannot take, or that fails to read, is not tried again as
  a PDF.

### LaTeX source (`FEATURE_LATEX_SOURCE`, ADR 0008)

With the switch on, the upload form also takes a `.tex` file or a `.zip` of a LaTeX project (the
"Main file" field names the main file of a zip that has more than one). Not a PDF, so none of the
PDF checks apply; its own (`source/intake.py`, `web/archive_intake.py`):

- **Zip rules.** At most 20 MB zipped (the upload limit), 100 MB unpacked, 500 entries (folders
  count), 50 MB a file, a member may expand at most 200 times (over 1 MB), depth 8. Refused:
  absolute paths, `..`, drive letters, backslashes, control characters, a name used twice,
  symlinks, devices, encrypted members, nested zips, EPS and SVG, and any extension off the
  allowlist (`.tex .sty .cls .bib .bbl ...`, `.png .jpg .gif .pdf` for figures). Build leftovers
  (`.aux`, `.log`, `__MACOSX`, ...) are skipped. A header that lies about its size is caught
  while the bytes are read.
- **Main file.** The `.tex` files with a document class and a document body that no other file
  includes; one is the answer, several are narrowed by folder depth and a usual name (`main`,
  `paper`, ...), else the person names it.
- **Lint** (defence in depth, `source/lint.py`): `\write18` and its spellings, `\openout`, a
  pipe in `\input`, `\directlua`, shell-escape packages, and a file argument that is absolute,
  goes up, names a home folder or is a URL. Two things are no refusal. A class or package file
  of the upload (`.cls .clo .sty .bst`) that fails the lint, as a journal's own `elsarticle.cls`
  or `revtex4-1.cls` does with its `\openout`, is left out of the project LaTeXML gets
  (`source.lint.left_out`, `convert._project`), and the document is read with LaTeXML's binding
  as if the file had not come with it; the upload is still refused when a file names that file
  with its suffix in `\input`, `\include` or `\InputIfFileExists`. Such a file cannot stay in
  the project unscanned: 88 of LaTeXML 0.8.8's bindings load the raw file of their own name
  (`algorithm`, `revtex4-1`), which they find once the project holds one, and the `latexml`
  package's `rawstyles` and `rawclasses` options read any. And an absolute path in
  `\bibliography` or `\addbibresource` (the author's own machine) is no refusal; `..`, `~`, `|`
  and URLs stay refused there too. The lint does not keep LaTeXML from the database: with no
  compiled `.bbl` in the upload, `latexmlpost` looks the name up, and an absolute path that
  exists in the sandbox is read into the page. Only the upload and the TeX system tree exist
  there, so what can be reached is a `.bib` that ships with TeX; bibunits' `\putbib[...]`, which
  the lint has never scanned, reaches the same files. The sandbox is the limit here.
- **Pages** (for the quota, counted at upload as an estimate): one per 3,000 characters of TeX or
  per figure (`\includegraphics`, a `tikzpicture`), whichever is larger, at least 1; more than
  `MAX_PAGES_PER_JOB` is refused. Beamer decks are refused ("Upload the compiled PDF").
- **Classes and packages** (`source/support.py`, `SUPPORT`). Each class and package is on one of
  three lists. `bound`: LaTeXML 0.8.8 ships a binding for it (43 classes, 356 packages; a test
  where LaTeXML is installed compares the lists with `LaTeXML/Package/`, so an upgrade fails it
  until they are copied again). `plain`: read without a binding; for a class, its commands
  carry layout, so it is read as an article (`scrartcl`, `scrreprt`, `scrbook`, `memoir`,
  `extarticle`, each kept only while a small document of it converts with no error); for a
  package, its binding loads nothing with the TeX tree hidden and the document is read without
  it (`babel`: a command of it that the document uses stops the job). `refused`: refused at
  upload by name, before anything is queued or counted (`source.intake.check_support`, run
  again in the conversion child): the `exam` class (`source_unsupported_class`; read without
  its rules, its solutions and correct-answer marks would reach students) and the `csquotes`
  package (`source_unsupported_package`; loading it alone gives 24 errors here). The answer
  says to compile the version students should see and upload the PDF. The main file's literal
  `\documentclass` and the `.tex` files' literal `\usepackage` lines are read, comments
  removed, names compared in lower case. A class on no list goes on to LaTeXML, which falls
  back to its "OmniBus" guess, and the report stops the job if errors follow (below). Which
  other bindings only load a package's own TeX and so fail here is found by the package sweep
  (WS18.0), which moves each to `plain` or `refused`.
- **TeX package names** (`source/tex_distribution_names.txt`). The image build
  (`readablestem ops image-facts --write`) writes the names of TeX Live's packages and of the
  files they install, from texdoc's data that `texlive-base` brings, and records their number
  as the image fact `tex_names`. When the job stops because a package's commands are not
  read, a package on that list is "a package this tool cannot read yet: upload the PDF", and
  one not on it is the instructor's own: "this tool does not read package files from the
  upload: copy the definitions you use into the source". Without the file (the repository, an
  image built without LaTeXML) the sentence says both.
- **The job.** The upload is stored as an envelope (`source/envelope.py`, media type
  `application/x-readablestem-tex` or `-zip`); the worker hands it to the converter like a PDF and
  `pipeline.run.convert_pdf` passes it to `source.convert`, in the same conversion child
  (`web/isolated_convert.py`). The child checks everything again, unpacks into a private temporary
  folder, runs LaTeXML in the sandbox (`core/sandbox.py`, `source/latexml.py`; docs/security.md,
  "Running uploaded TeX"; `source/compat.tex` is read before every document: an empty
  `\lstlanguagefiles`, which LaTeXML's `listings` binding digests and cannot find with the TeX
  tree hidden, so a document that loads `listings` is read instead of stopping, and an
  `\orcidlink` that sets nothing), and `source/ltx_reader.py` turns its XHTML into elements: headings,
  paragraphs, lists (a list nested in an item, a contents entry's sub-entries included, is read
  as items of its own one level down; the item keeps only its own words), tables, exact
  equations (LaTeXML's MathML through the sanitiser, accepted), and figures with the project's own picture through the ordinary figure step. A formula
  LaTeXML could not read, and a figure with no picture, are required decisions. **Which picture
  a name means** (WS18.2) is decided as LaTeX does it, not by the suffix as written: the reader
  takes the first entry of LaTeXML's `candidates` for the graphic that is inside the project and
  of a kind it reads (`.pdf .png .jpg .jpeg .gif`); with none, the written name with those
  suffixes in that order, as written and in capitals (pdfTeX's order); `\includegraphics{fig1}`
  finds `fig1.png`. `.eps` and `.svg` stay unread (a figure with no picture, as before), and what
  the picture is is decided from its bytes (`figures.figure_png`), not its name.
- **Nothing left out unsaid** (SW42.4). A picture outside a float (centered, in a sentence, in a
  list item, in a table cell) is a figure of its own straight after the block that holds it; a
  picture in a cell makes its table a required decision (`source.read` / `source_table_picture`),
  since the cell reads as empty. A float reads its tables or pictures, the first with the
  caption, then everything else in it in order (the words beside a picture, a note under a
  table, subfigures); a `\captionof` caption goes to the picture just before it. `\intertext`
  is a paragraph between the equations, the paragraphs of a `quote` or `quotation` environment
  are a block quotation (`role="quote"`; `verse` stays plain paragraphs), `\date` is a line of its own, and a block that holds its
  words with no paragraph inside is a paragraph. A theorem's or a proof's title and the term of a
  `description` are read as any words are, and open the paragraph after them (a term and its words
  are a glossary entry, docs/output.md); before a formula, a list or a table they are a line of
  their own. A list item's blocks are read in the order of the source. After the walk the reader counts what no
  rule read and no entry of its skip list (`ltx_reader.SKIP`, each entry with its reason)
  covers: `SourceReport.unread_words`, `unread_pictures` and the first 12 words. Either above 0
  adds the required notice `source_unread`, whose line on the job page gives the counts and the
  first words, and the finished job has the gap note "Parts not read" (`states.gaps_of`), so it is "Partly converted", never "Converted".
  Three more lines go through `core.page_checks` (`convert._source_lines`): `source_unplaced`
  (required: LaTeX reported errors the reader could not tie to a place, counted; it holds the
  document until a person has looked), `source_figure_missing` (required: pictures the source names
  that are not in the upload or cannot be read, counted) and `source_not_compared` (how
  the file was made): no compile witness runs for a job and nothing prints a Word source, so the
  text was not compared with its printed pages. The job page says so once, in `#results`, for both kinds, and the record lists it as not checked. It is true of every source and
  says nothing of this one, so it holds nothing.
- **A formula is read the same wherever it stands**, in LaTeX and in Word: in a sentence, a
  heading, a note, a term or a figure's caption it is an equation element of the block that holds
  it, so it is written as maths, and one that could not be read is that equation's one required
  decision. A table keeps the formulas of its cells and caption as LaTeX beside their words
  (`TableCell.latex`, `TableGrid.caption_latex`), so there the table is the required decision
  (`source.read` / `source_formula_unread`). Where only plain words can stand (`caption`, a list
  marker, a Word picture's alt text) a formula is said in words, never written as LaTeX code.
- **Front matter and table heads** (SW18.3, WS18.10). The title is a heading with no `\thanks`
  in it; the `\thanks` of the title is a line of its own after it ("(note: ...)"). Each author
  is one paragraph: the name, then the lines under it (where they work, an address, an email),
  each on its own line, and the author's own `\thanks` as " (note: ...)" after them. A
  cell of words and formulas is the whole cell as math (`TableCell.latex`, the words in
  `\text{}`; `mathml`: LaTeXML's MathML for each formula and `<mtext>` for the words, through the
  sanitiser); a cell that does not pass is its text. The reader fills the fields of today's
  content model that the PDF path fills and it did not: `TableGrid.header_cols` (the leading
  columns LaTeXML wrote as `th`; nothing is guessed from the look of a table), and it counts
  the color `xcolor` sets on words (by the PDF path's own rule `contrast.is_run_colour`) for
  the `colour_used` notice. Runs for emphasis, line breaks, notes, roles, the language of a
  span and the quotation and `babel` definitions need Element v2 (WS16.2) and WS18.2 and are not
  read yet.
- **One at a time.** A source conversion takes a machine-wide lock (`sandbox.exclusive`, an `flock`)
  before LaTeXML starts and others wait for it, so the sandbox's limits (4 tasks, 512 MB of address
  space each) bound the whole server and not each conversion. The queue already converts such a
  document alone; the lock also covers one whose abandoned conversion is still ending.
- **What the limits stop** (measured 2026-11-25 on the 73 public arXiv sources of the census,
  LaTeXML 0.8.8, pandoc 3.7; nothing was changed for it). The "time limit" group is the memory
  cap, not the clock: of the 12 sources that stop there, 11 end in Perl's own "Out of memory"
  or a crash at the 512 MB address-space cap, between 25 and 130 s in (the twelfth,
  2412.05104, crashes in `latexmlpost` at 2 GB too). With 768 MB, three of
  them (2503.02921, 2412.12319, 2503.00504) convert in 28 to 110 s; 2303.02529 converts at
  768 MB with the group's resident cap raised and crashes in `latexmlpost` without; 2504.19306
  needs more than 768 MB resident (1 GB of address space, 220 to 320 s). They have no cause in
  common that can be removed: no raw package was loaded, the XML is 0.8 to 12 MB, the memory is
  the document (up to 1,600 formulas). The other 7 would
  end in a package, a class or a missing file anyway. Each of the five that converts is a real
  conversion (words within a few percent of the source, math is MathML, no error node;
  `source_error` is raised for two of them). Raising the cap to 768 MB makes the sandbox's
  bound 4 x 768 MB = 3 GB (`sandbox_total_bound_mb`) and means the group's resident cap goes
  with it; that is a decision for the owner of the limits. Separately, the program has ended
  but not exited in 6 of about 100 runs (all its output written, the sandbox waits for the wall
  limit): not reproduced on demand, so not worked around.
- **Journal classes are not read, and reading the upload's own class file is not the way.** A
  class with no LaTeXML binding is read as LaTeXML's "OmniBus", and the class's own front-matter
  commands (`\aff`, `\corresp`, `\affil`, `\jvol`, `\startlocaldefs`, 27 for `mdpi`) are
  undefined: that is the stop. No binding of LaTeXML 0.8.8 under another name reads any of the
  eight classes seen (`ametsocV6.1`, `mdpi`, `jfm`, `jpp`, `ar-1col-S2O`, `imsart`, `sn-jnl`,
  `SciPost`), so there is no table of class to binding. Reading the class file bundled with the
  upload (`\usepackage[localrawclasses]{latexml}`, LaTeXML's own switch for files of the
  project only) turns two refusals (`ametsocV6.1`, `jfm`) into conversions with no error that
  have lost the authors and their affiliations, because the class keeps them for its own
  `\maketitle`; it was not built. A source that stops on its class keeps stopping.
- **TeX Live is not read.** LaTeXML finds a package's own TeX with `kpsewhich`. With TeX Live's base
  installed (the image has `texlive-latex-base`, which `latexml` depends on) it then reads raw TeX for a
  package it has a binding for and runs expl3 under its own interpreter: `\usepackage{siunitx}` took 72 s
  and ended in over 100 errors (found by the CI job that runs the real sandbox). LaTeXML is told to
  look for a program that does not exist (`LATEXML_KPSEWHICH`, `source/latexml.py`), so it uses only its own
  bindings, as it does where TeX Live is not installed: 2 s and the right answer. A package it has no
  binding for is then an unknown-command decision, never a slow raw-TeX run.
- **Review.** A source has no pages to show, so its review is the list view; the split view
  redirects to it (at the item asked for, `#item-<id>`), and the list shows no "Review screen"
  or "Page changes" link. A formula with no picture offers "Leave as written" in place of "Keep
  as image" (`web.review.reject_keeps`): the student file shows its LaTeX, marked "Not
  converted", never "The original image is not available."; an item with no picture and no
  text (a source table) offers no such choice, and a posted one is refused.
  `DocumentResult.origin` is `latex`; the student note says "a LaTeX source" (`checked_words.source_noun`,
  the one function for the noun: the job page, the review list, the record and the stop advice use
  it). "Upload a revised version" is not offered on a source job (`_job_body.html`, `_job_exam.html`),
  and `/app?revises=` and a `revises` upload for one are refused with `revise_source` (WS18.8).
- **After a start.** While the new server probes its sandbox, a queued source job keeps its place and other
  jobs go on (`Worker._queued`). If the probe does not pass, the job ends as `source_unavailable`.
- **Failure.** A source that cannot be converted fails the job with `source_failed`,
  `source_unreadable`, `source_refused`, `source_unavailable`, `source_busy` (the machine had no
  room to start LaTeXML, or for pandoc's threads: "The service is busy ... Upload it again"), `source_timeout` (the program's own time or memory limit: a macro that
  calls itself, a very large file; not offered "Try again") or `timeout` and the message "Upload
  the PDF instead"; nothing half-made is kept. A Word file read from the file itself that fails has no
  PDF route to fall back to (with the switch off the PDF is made at upload, by LibreOffice, and
  its pages are what is charged; a job made from the Word file has no such PDF), so its job page
  says what to do: save the Word file as a PDF and upload that (`kind` "docx" in the job's
  `error_detail`, `views.WORD_STOP_MESSAGES`). If LaTeXML or the sandbox is missing, the upload
  itself is refused at once.
- **Lost content stops the job.** LaTeXML exits 0 when it drops content; what it said is in its
  log (`out/latexml.out`, `out/post.out`), which `source.report.parse` reads into
  `DocumentResult.source_report` with the error nodes the reader found (`SourceReport`). A loss
  outside a formula stops the job (`source.report.stop`): `source_missing_file` (an `\input` or
  `\include` that is not in the upload, or a `\bibliography` whose `.bib` is not: the one error of
  `latexmlpost` that stops a job), `source_loop` (LaTeXML itself says a command calls itself:
  "expands into itself", or Perl's or LaTeXML's "deep" or "excessive recursion" for a nest that
  never closes; the sentence names the command when LaTeXML does, and says that trying again
  will not help and to look for the command on one's own computer; a loop LaTeXML does not name,
  like two commands calling each other, or one that only grows, is told from a very large source
  by nothing in the log and ends at the time or memory limit as `source_timeout`, which says
  "time or memory"), `source_syntax_error` (an unclosed brace or environment,
  with its file and line; or a `^`, `_`, `&` or `#` in running text, named with what to write
  instead), `source_unsupported_class` / `source_unsupported_package` (no binding,
  and the document used what it defines; a `.sty` in the upload is not read either; a class read
  as an article is never named as the cause; a package with no binding whose command is the
  log's first error is the cause even when a syntax error follows, as an mhchem charge does) or
  `source_undefined`. A command in a formula is left to the decision of the item that shows it
  only when that item holds one (`SourceMark.decided`); any other stops the job. The job page names the files and commands from `Job.error_detail` (at most
  20, nullable JSON, migration `3c9a4e7d1b62`): document content, so never logged, cleared on
  "Try again" and deleted with the job. A command LaTeX did not know inside a formula, and a
  picture that is missing or of a kind not read, is a required decision on the review list with a
  sentence naming it; warnings never block.

### Several files in one upload

The upload field takes up to `access.files_per_upload(tier)` files (30 for invited people and pilots, 10 for an
account made by open sign-up); more are refused whole. `app.js` checks the number, each file and the total as
soon as they are chosen. Each file becomes **a job of its own**, with the course, exam and keeping choices of
the form (`routes.jobs._place_files`, `intake.store_job`), and each is held to every control an upload has:

- the probe, in a child process with its own 30 s (all the probes of one request share 180 s, so ten files
  that hang can't hold the person's upload slot for five minutes). When all the files are PDFs, or PDFs and LaTeX files, two PDFs
  are checked at once while nobody else uploads (`uploads.ChecksAhead`), each in its own process: the next file
  takes a place of `MAX_CONCURRENT_UPLOADS` that no upload uses, and one place stays free for the next person.
  The files are placed in order whichever check ends first. A check that was too slow beside others, or that the kernel ended for want of memory, is run again alone, and the
  rest go one after another; the time that cost, and a wait for a place, is added to the 180 s;
- the daily pages (`quota_days`, one conditional UPDATE in the job's own transaction), the documents waiting
  or converting (the same 30 or 10) and 40 kept (`intake`), checked for each file: one that does not fit is
  refused and the others still go in;
- the rate limits: the request counts once against the address (`upload`) and once for each file against the
  person (`upload_user`: 15 in ten minutes for an account made by open sign-up, 60 for an invited or office
  account, `access.uploads_per_window`). The same bytes twice in one upload are converted and counted once
  (`routes.jobs._without_repeats`);
- the token, once, and the upload gate (one request in progress for each person).

One file is answered with 303 to its job page, or the upload form again with the reason. Several are answered by
**post-redirect-get**: the outcome of each file is stored for an hour under the person (`upload_results`,
`web/upload_result.py`; names and numbers, no document content, deleted with the person and by the hourly
purge) and the POST answers 303 to the batch page, so a refresh uploads nothing. The outcomes are not carried
in the URL or the session cookie, because the reasons name the files and a file name never goes in a cookie. A
revised version (`revises`) replaces one document, so it takes one file.

**Word and PowerPoint among several files, and large ones.** A `.docx` or `.pptx` among the files is made into a
PDF in the sandbox (above) first, one after another, and from there on the PDF is what is probed, stored,
counted and converted. The conversions of one request share `OFFICE_BUDGET_S` (180 s); a file the time ran out
for is refused (`office_budget`), and the probes keep their own 180 s. A Word file whose PDF is over the page or
size limit of one conversion is kept for choosing its pages like a large PDF, as the PDF (never the Word file).
A PDF over `MAX_LARGE_UPLOAD_MB` is `too_large`. A Word file can be a revised version if it fits one conversion;
a large one can't.

### The batch page (`web/routes/batch.py`)

`GET /app/batch/{id}` (`batch.html`, `_batch_rows.html`) answers an upload of several files: a row for each
document in the order sent, with its state and next step as they are now (`documents.DocumentRow`, "Job states"
below), one line on what to do next, the files not uploaded with the reason for each, and the large files
waiting for a choice of pages. It is kept an hour (`upload_results`); past it, and for someone else's or a
malformed id, it is the same 404, and the documents are in My documents.

- `#batch-summary` stands in a **polite live region** with the counts in one sentence and no names. While a
  document is waiting or converting, htmx polls the page with the version of what it drew
  (`documents.list_version` over the batch's ids, and the minute, so the time since the upload is never
  stale): 204 while nothing changed, else the rows, with the summary rewritten **out of band**
  (`hx-swap-oob="innerHTML"`). The live region's node stays, because a replaced node is not announced. The
  links keep their ids (`batch-doc-…`, `batch-act-…`), so htmx keeps the focus. When nothing is unfinished the
  polling stops.
- **Download all** (`/app/batch/{id}/download`, `routes/bundle._zip_response` for the batch's ids) is offered
  once nothing is waiting or converting: the batch's documents with no decision open, by the same rules as
  "Download all" in My documents. The page says how many were left out for their decisions; 409 when none is
  ready.
- A new account whose allowance does not cover the pages still to read is told before it runs out
  (`quota.part_read_today`).

### Large files in parts (`web/pending.py`, `web/routes/parts.py`, `web/ranges.py`)

A PDF over `MAX_PAGES_PER_JOB` pages or `MAX_UPLOAD_MB`, and within `MAX_SOURCE_PAGES` pages and
`MAX_LARGE_UPLOAD_MB`, is not turned away. It is kept as a **pending upload** (`pending_uploads`: the bytes, the
page count and the course, exam and keeping choices made with it), nothing is converted or counted, and the
person is sent to `/uploads/{id}`:

- **The page** suggests parts (`ranges.suggest_parts(total, limit, taken, left=, chapters=)`): as few as fit and
  of nearly equal size; the first sized to the pages left today, so one is never suggested that today's pages
  can't start; and where the PDF has top-level bookmarks (`pdf_probe outline`, read in the child process; none
  or a failure means even cuts; read the first time the page is opened, then kept in memory, `pending.OUTLINES`,
  until 10 minutes after it was last asked for or the file is deleted) a part ends before the latest chapter start that leaves it at least half the
  limit. The summary says from one count (`ranges.schedule`) which parts start now and which can start after the
  reset. The page does not start the later ones: the file stays, and they are sent again.
- **One field.** The text box `#parts` is the form's one field: one part on each line, ranges with a hyphen,
  joined with commas, pages numbered from 1 as in a PDF viewer. With script, `static/parts.js` builds its lines
  from two page fields (`data-parts-builder`, `data-add-part`, `data-remove-part`) and folds the box away
  (`data-parts-advanced`, open when it has an error). What can't be used is said in words naming the part and
  the page (`ranges.parse_parts`). The preview (`ranges.preview`, `GET /uploads/{id}/preview`, htmx, 250 ms after
  typing stops) marks the part that is wrong and still counts the others; its summary goes into
  `#parts-summary`, a live region updated out of band. Pages already sent are left out and can't be sent twice.
- **Cutting.** Each part is cut out in the probe's child process (`pdf_probe extract`, same memory cap, 60 s),
  checked again by the probe like any upload and must be at most `MAX_UPLOAD_MB`. A part over it says so and
  offers the shrink.
- **Shrink** (`shrink`, checked by default for a file that is large because of its pictures): pictures sharper
  than 200 dots per inch are saved at 150 as JPEG at quality 80 (`Document.rewrite_images`); text is not touched.
- **Quota and caps.** The parts are started in order, each through `intake.store_job`. The first that does not
  fit stops the run, and **the file stays** (with the pages sent recorded in `done_pages`) so the rest can be
  chosen when the count starts again.
- **Each part is a document** named "chapter2 (pages 31-59).pdf", with `jobs.part_group` (the pending upload's id)
  and `jobs.part_label`; its page links its siblings in page order (`_job_parts.html`). Finished parts can be
  joined into one file (`web/combine.py`, docs/output.md "Combining the parts of a long source"). The combine page
  says once when a part's language is assumed or mixed and unconfirmed, or the parts share no majority language
  (`CombineView.language`); each part keeps its own language in the file.
- **Scanned and handwritten pages.** With the offer on and the box not checked, the upload probe's count
  (`page_type.ImagePageCount`) is kept on the row (`pending_uploads.scans_json`) and said in the words of every
  other place (`routes.jobs.scans_note`). A file within the limits of which more than half the pages are such
  pages (`ImagePageCount.mostly`) is kept the same way: its page asks whether to keep those pages as pictures or
  read them (only to read them when every page is one), nothing is converted or counted before the answer, and
  the answer (`POST /uploads/{id}` with `whole=1` and `images=pictures|read`) makes one document. When no room
  for a waiting file is left, it is converted at once.
- **Two sizes, each named once.** "One document" is up to `MAX_PAGES_PER_JOB` pages and `MAX_UPLOAD_MB`; "one file"
  is up to `MAX_SOURCE_PAGES` pages and `upload_limit_mb`. The words are `uploads.one_document`, `uploads.one_file`
  and `uploads.zip_limits` (the template globals `one_document`, `one_file`, `project_zip`); no template or
  refusal types a limit as a number.
- **Retention.** The pending upload is deleted `RETENTION_HOURS` after it was made, by the hourly purge
  (`ops.retention.purge_pending`), by the person (asks first), when its last page has been sent, and with the
  person (`erase_user`). Past its time it answers 404 at once. At most 2 wait for each person
  (`pending.MAX_PENDING_PER_USER`). It is not a job: not in the queue, not in the 40 documents a person may keep.

### Several files, courses and download all

My documents (two or more ready documents) and a course's page (`/app/documents?course=<id>` is its list) offer
one zip of the ready ones (`web/bundle.py`, `web/routes/bundle.py`):

- Only a finished document with no decision open goes in. One with decisions open is a draft, and the single
  download asks first; the zip leaves such documents out and says so in its `contents.txt`.
- Names are the single download's (`routes.jobs.download_filename`: the uploaded file's name and the start of the
  id, or the title's slug when that name has no letter or digit), so two uploads called "notes.pdf" never
  overwrite each other. `contents.txt` maps each file to the upload it came from, and each document's review
  record is beside it as `records/<name>.csv` (the owner's CSV).
- It is built in memory, at most 25 documents and 80 MB of files, newest first, with fixed timestamps so the same
  documents give the same bytes. My documents lists the ones that did not fit, to download from their own pages.
- `?format=docx` (only where pandoc is installed; at most 10 documents, because each is a pandoc run) and
  `?format=epub` make the same zip of those files (`web/routes/exports.py` `make_file`); a document that can't be
  made in the file type is left out and counted in `contents.txt`.
- It is a plain GET for the owner, like the single download: the deletion clock of the documents in it restarts,
  each counts as downloaded in that file type, a stranger gets a 404 for someone else's course, and with courses
  switched off the course route is a 404.

### Sharing a document with named people (`web/shares.py`, `routes/sharing.py`)

The owner of a finished document can let named people open it, for a colleague or an accessibility coordinator
who should read it or review it with them. Students get the file from the course, not from here.

- **The owner's side.** `/jobs/{id}/share` (linked from the job page's fold `#settings`): add a person with a
  right, the people with access, who has it through the course, and the document's address to send. Nothing is
  emailed. At most 10 people for each document; the sample document and an unfinished one can't be shared; the
  owner's own address is refused. The address is stored in lower case and matched as the same whole address (an
  alias does not match; `shares._ADDRESS`: no `*` or `?`, a dotted domain); there is no domain rule and no `+tag`
  folding. The sign-in wording names only the providers this server has (`routes.sharing.sign_in_words`). The
  right's choice and the list of people are `components/people.html` (`role_choice`, `people_list`), shared with a
  course's page. `static/copy-link.js` shows the copy button (`data-copy-target`, `data-copy-state`); without
  script the address is copied by hand.
- **The shared person's side.** They sign in as usual with that exact address, and see the document in My
  documents and at its address. A person who can't sign in at all (not on the allowlist, in allowlist mode)
  can't use a share.
- **Rights.** `view`: the job page, the student page, the crops, every download, the review record and its CSV,
  all only once the document can leave without a draft banner. `review`: also the review screen, its list, page
  and region pictures, accept many, Symbols and every decision and edit, with Undo. The owner alone: delete,
  retry, title, contact, language, keep, a revised version, combining parts, "Download all", the course
  notation, and sharing.
- **Three audiences of the job page** (`views.audience_of(role)`): `owner`, `reviewer` (a `review` share) and
  `reader` (a `view` share). A reader gets `job_reader.html` (`_job_reader_body.html`, `_job_files.html`), with
  nothing about posting, decisions, checks or the owner's course; the state `being_checked` is their
  `needs_decisions`, with no number. A reviewer gets the owner's page without the owner-only blocks. A reader
  never gets a draft: `/view` and `/listen` ask the one export-state function (`output.shown`, as the downloads
  ask `output.check`). Every partial starts with a comment naming its audiences
  (`{# Audiences: owner, reviewer #}`); `tests/test_audit_authz.py` parses the includes and fails when a partial
  is reached by an audience it does not name.
- **Drafts are made in the checker's words, once for each version.** The stored page is the student file. A file
  that leaves as a draft is made from the stored result with `audience="checker"` (`routes.jobs.served_html`) and
  marked as a draft; that page is not stored. The web process keeps the last one of each document in memory
  (`web/drafts.py`: at most 64 MB in all, 32 MB for one page, 5 minutes after it was last asked for), because the review screen's frame asks for
  it at every page turned. The access check is asked first, on every request. The page is kept by all it is made
  from: the row's status, attempt, `result_version` and `output_version`, `RENDER_VERSION`, the count of open
  decisions, the day of the last one and the run options with the course's notation; so a write needs to tell
  nobody, and two web processes are each right on their own. Beside it are the document's equations as its last
  page was made with them (`drafts.cleaned_equations`, 16 MB in all, 8 MB for one document): the next page, draft
  or student file, cleans only the new ones, and one that left the document leaves with that page. Both leave the
  memory with the document (`ops.retention.delete_jobs`); a deletion made by another process, as the hourly purge
  is, leaves them there until their 5 minutes are over, and nobody can ask for them. While somebody compares the
  document with its PDF page by page (`GET /jobs/{id}/preview?page=N`), a finished file is kept in the same 64 MB
  in the same way, by the row's versions and its renderer's, and beside either kind stands where each PDF page is in
  it (`page_cut.places`: numbers only, 2 to 40 KB, counted in the 64 MB): the whole file is parsed once for each
  version, not at every page turned. See docs/output.md "Audiences of notices".
- **One check.** Every route loads its job with `job_access(session, job_id, user, need)`, with `need` `"view"`,
  `"review"` or `"owner"`. A stranger or someone whose share was removed gets the same 404 as for an id that does
  not exist; a shared person asking for more than their right gets a 403 page. A document past its retention time
  is a 404 for everyone. The share is read on every request, so removing it works on the next click.
- **Who did what.** A review edit is stored with the person who made it (`ReviewEdit.user_id`), and the review
  record names them (`shares.names_of`; "The review record" below). Undo only takes back a write the person made
  themselves. A share applies only to a sign-in that proved the address (Google's verified email, Microsoft's
  `xms_edov`), see docs/security.md.
- **Limits and cost stay the owner's.** A model re-read a reviewer asks for counts against the owner's day
  allowance, spend pool and the document's caps; the reviewer's own rate limits still apply. A viewer's download
  and a reviewer's decisions do not restart the deletion clock (`routes.jobs.restart_owner_clock`), and only the
  owner sees what a conversion cost.
- **Deletion.** Deleting the document or its time passing deletes its shares (`ops.retention.delete_jobs`);
  erasing a person's account deletes the shares of other people's documents that name their address, and their
  review edits.
- **Not in this version.** No links that work without signing in, no expiry of a share's own, no email, no "shared
  by me" overview.
- Tests: `tests/test_job_shares.py` (the matrix of every job route against the owner, a viewer, a reviewer, a
  removed person and a stranger), `tests/test_audit_authz.py`, `tests/test_web_auth.py`.

### Course grants (`web/shares.py`, `routes/courses.py`, `FEATURE_COURSE_GRANTS`, WS27.1)

An owner gives a person, by the address they sign in with, the right to `view` or `review` every
document of one course, now and later. Behind `FEATURE_COURSE_GRANTS` (off in code and in the
production profile). Off, there is no
People row, the two routes answer the same 404 as a wrong address, and a `course_grants` row
that exists gives **no** right. Before turning it on read docs/deploy-railway.md, "Before
`FEATURE_COURSE_GRANTS` is turned on". docs/security.md, "Course grants", has the access rule.

- **Table.** `course_grants` (`id`, `course_id` FK to `courses` ON DELETE CASCADE and indexed,
  `email` the sign-in address in lower case (320, indexed), `role` `view` or `review` (a CHECK),
  `created_at`; unique on `course_id` and `email`). Migration `d3a8f1c5e692`, after
  `c5d9e1a3b7f4`; the downgrade drops the table (the grants are lost, the documents are not).
- **The rule is `shares.role_of` alone.** The highest of: owner; the document's `job_shares` row
  for the person; a `course_grants` row on `job.course_id` for the person, when the course is the
  owner's own and grants are in force. The `job_access` signatures did not change: the setting
  reaches `role_of` through the session (`db.make_sessionmaker(..., course_grants=...)` puts a
  callable in `session.info`, read per request by `shares.grants_in_force`; a session made
  without it counts as off). Rank never exceeds `review`; `is_owner` and every owner-only route
  stay owner-only.
- **People** (`_course_people.html`, a row of `GET /courses/{id}`, owner only): the people
  and their right, the add form (the share page's words and validation, `shares._checked_person`),
  change and remove next to each person, at most 10 people. Plain forms, no script. Nothing is
  emailed: the page says to tell the person. Remove is a POST whose answer is the question
  (`course_person_remove_confirm.html`).
- **The document's share page** lists, read-only, the people who have it through the course with
  their right, and links to the course. The review record is unchanged: only
  the owner sees addresses.
- **"Shared with you"** also lists the documents reached through a course, grouped under the
  course's name, each document once; one shared directly as well shows the higher right.
- **Deletion.** `notation.delete_course` deletes the course's grants; `ops.retention.erase_user`
  deletes the grants that name the erased address and those on the erased person's courses.
  Removing a document from a course (or the document expiring) ends the grant's reach to it.
- **Money.** A grantee's re-read goes through the same `reread.read_equation` as a reviewer's:
  the owner's allowance, pool, per-job cap and rate limit (`job.user_id`).
- **Logs.** `course_grant_set`, `course_grant_removed` and `course_grant_refused`: course id,
  right and a category; never an address. Flash notices carry no address.
- Tests: `tests/test_job_shares.py` (the course actors in the route matrix, the setting off,
  covered from the moment a document joins until it leaves, expired before any grant is read, who
  may give a grant, the limit, what the owner and a grantee see, "Shared with you", erasure),
  `tests/test_web_courses.py`, `tests/test_web_migrations.py`, `tests/test_web_auth.py` (CSRF).

### The sample document (`web/sample.py`)

Someone with no documents is offered a sample (`#sample`) beside the upload form. `POST /sample` (token, rate
limited) puts a finished **recorded conversion** in the person's list and sends them to its page; opening it again
returns the same one. It is OpenStax *Physics* 2.3 (CC BY 4.0, 13 pages, the committed `web/demo/report.json` and
`source.pdf`: a real run with the models), with the pictures cut from its pages as a conversion cuts them
(`pipeline.run.recrop`) and the file written by today's assembler: the sample shows the current output, not the
output of the day it was recorded. That takes about three seconds, so the image build does it (`readablestem ops demo-sample`
in the Dockerfile writes `web/demo/sample.zip`, 4 MB, never committed) and the app reads the file, once for each
process. The file says what it was made from: a hash of the demo's files, the package's code and MuPDF's version. When it
is missing, as in a checkout, or damaged, or made from anything else, the first person to open the sample waits while
the app makes it. The sample's page reads only its title, authors and license, from `report.json`.

- **No model call for anyone**, no pages (no `quota_days` row) and no spend (cost 0), and it takes no place from
  the documents waiting or kept (`Job.is_sample`, `intake.live_job_count`).
- **Not in the numbers**: created already aggregated, no usage event is written for it (`events.is_sample`; no
  questions after its download), and its review actions are left out when it is deleted (`ops.retention`).
- **Theirs to use**: reviewing, deciding, previewing and downloading work as for any document, and the same clock
  deletes it. It can't be shared or named as the earlier version of a revised upload, and its page says where it
  comes from and its license.

## Job states (`web/states.py`)

One function, `states.state_of(facts)`, says what state a job is in from its stored facts: its status, error code,
tries, attempts, lease, sample flag and open decisions, and for a finished job with an outcome code its stored
result. `states.load` does the same for a list from the jobs' columns alone; it reads a stored result only for the
notes to word, never to count its decisions or equations again. A result a later version made is first checked to
be readable. Every surface prints what it returns,
and none keeps its own words: the job page and its polled fragment (`data-title` and `data-summary`, for the tab
title and the browser notice), My documents, the batch page, the parts of a file, the review's done panel, the
record, the retry route's offer and the admin queue. `components/status.html` draws the icon and the word.

| Key | Label | When | Group | Next step |
|---|---|---|---|---|
| `waiting` | Waiting | queued | working | none |
| `waiting_reset` | Waiting until {time} | queued, today's budget spent | working | none |
| `converting` | Converting | running, its lease current | working | none |
| `restarting` | Restarting | running past its lease, put back after a lost attempt, or given back by a stopped worker (`jobs.given_back` above 0) | working | none |
| `stopping` | Stopping | running, the owner canceled it (`jobs.cancel_requested_at`) | working | none |
| `canceled` | Canceled | failed with the code `canceled` | needs | convert it |
| `stopped_file` | Stopped: this file cannot be converted as it is | failed by the file (encrypted, unreadable, scanned, no content, ...) | needs | upload it again, or read its scanned pages |
| `stopped_service` | Stopped: not caused by your file | failed by the service, a try left | needs | try again |
| `stopped_no_tries` | Stopped | failed by the service with no try left, or a stop a try can't help | needs | upload it again as a new document |
| `stopped_limit` | Stopped: too large for one conversion | the job's own caps, out of memory | needs | upload it again |
| `stopped_unknown` | Stopped | a missing or unknown code; names the step it stopped in | needs | try again |
| `needs_decisions` | Needs review | finished, decisions open (a reader is told `being_checked`) | needs | review |
| `not_finished` | Not finished | finished, but the model service or the day's budget stopped before everything was read, and a try is left | needs | `strings.CONVERT_MISSING_ITEMS`, then review or download |
| `partly_converted` | Partly converted | finished, none open, a gap note | ready | the same, or download |
| `ready` | Converted | finished, none open, no gap note, and the summary says all was converted (below) | ready | download |
| `not_checked` | Converted | what would be `ready` or `ready_remains`, but nobody who can review it has opened the review, the student page or the listening page since it was converted (`jobs.opened_at`): the message asks them to look | ready | download |
| `ready_remains` | Converted, with notes to read | finished, none open, no gap note, but something is a picture, a page is left out or a structure check failed: the message says which | ready | download |
| `newer_version` | Converted by a newer version | finished, but its stored result holds a value this version does not know (the tool was rolled back; `Facts.readable`): the page and the file open, the review and the settings answer 409 (`app._on_unreadable`) | ready | download |
| `look_first` | Converted: {things} to look at | finished, none open, no gap note, but lines hold it until a person has looked (`holds` in `core.page_checks`): the message lists every one, then what remains | ready | the empty pages or the language when that is one of them, then download |
| `sample` | Sample | the recorded sample | its state's | open |
| `deleted` | Deleted on {date} | past its deletion time (the batch page) | needs | upload it again |

A finished job's gaps (an outage, a budget stop, pages kept as pictures) are notes under the state ("Outcome codes
on finished jobs", below). A stopped job says nothing about decisions in its old result and is not offered to be
kept longer: only the keys in `states.KEEPS` have something to keep. Steps are the owner's; a reviewer gets the
review, a viewer none. `State.download_in_status` puts the download beside the state only when the state asks
nothing first. `tests/test_web_batch.py` walks every key and checks each surface prints its label.

### What was checked

Every sentence about what was converted, checked or reviewed is made from one model,
`pipeline.checked.CheckedSummary`, by one module, `pipeline/checked_words.py`; no template writes such a sentence.
The summary is computed from the stored result (`checked.of_result`), once for a page, and is never stored. It
holds what was converted by kind (equations count only when the page's sanitizer accepts the MathML:
`safe_html.accepts_mathml`, which reads nothing aloud), what was not converted with its kind and page (each shown as a picture or, for an equation of a Word or LaTeX file, as its LaTeX text,
`Picture.as_text`), the pages left out, the structure checks, what people did for each decision
(`core.triage.review_load`), what is never checked, the day of the last decision and the version.

- The open count is `review_load`'s: `checked.open_required`, which `documents.open_decisions` (the stored
  `jobs.open_decisions`), `output.open_required` (the draft gate) and the state read, so the three never disagree.
- The state table reads it: with no gap note and nothing open, a job is `ready` only when nothing is a picture,
  nothing is left out and no structure check failed; otherwise `ready_remains`, whose message says what remains. An
  equation a screen reader gets as raw LaTeX is not converted. With no summary the job is never `ready`.
- A notice no decision stands behind can hold a document too. It says so once, in its row of `core.page_checks`
  (`holds`): comments of the PDF kept as paragraphs, tracked changes, hidden text left out, an assumed language, a
  file that looks cut off. `states._held` reads the rows, so the state is `look_first` and its message names them.
  The language and the cut-off file are questions only the owner can answer: they come first, with their step, no
  download stands in the status until they are answered, and a reviewer or reader is not told them.
- "Every part the tool found was converted." is the sentence for a whole job, never "Everything was converted": ink
  the tool did not find is not counted. A source file whose reader left words or pictures unread
  (`checked.unread_of`, from `SourceReport.unread_words` and `unread_pictures`) is not whole either, and the student
  note, the owner's lines and the record say so.
- The job page's lines, the equation row of its comparison, the review's done panel, the record and its CSV, the
  student note (docs/output.md), the EPUB's accessibility metadata and the Canvas README all print `checked_words`.
- A page made before the summary existed is made again when it is next opened (`routes.jobs.current_file`); until
  then a download of an older stored page has the old footer. Its EPUB says "This file does not record what was
  converted or reviewed" and an `accessibilityHazard` of `unknown`.

"Convert it in parts" for a job that is too large is not offered: no route does it from a stored job.

## My documents (`web/documents.py`)

`/app` starts with the upload form as one row, then the documents (`_documents.html`): one table for each
group with rows in it, in the order the work comes. `#group-needs` has documents with questions open, oldest
first (it is a queue, and the oldest is deleted first), then stopped ones, newest first, and large files whose
pages are not chosen yet (`pending-{id}`); `#group-working` is waiting or converting; `#group-ready` is
finished, newest first; `#group-canceled` is canceled or deleted. Each heading has its count. The order is
the state's group ("Job states" above). A row has:

- the document's title with the pages of a part, and under it the uploaded file's name when that says
  something else (`DocumentRow.file_note`);
- its state in words (`components/status.html`), and its deletion time when it is kept longer than usual or
  has only hours left. One sentence above the tables says when the others are deleted, whenever there
  is one (`DocumentList.undated`); the upload form's own line speaks only of the next upload;
- one next step (`act-{id}`: answer the questions, download, try again, or open for a converted document
  nobody has looked at), "Compare" (`cmp-{id}`) for a finished one that was a PDF, and Delete
  (`del-{id}`), which asks on its own page.

Someone with no documents sees the form as the page. Documents others shared are in
`_shared_with_you.html`.

Only the title and the fixes are read from each stored result, through JSON paths, and only for
finished jobs. While a document is waiting or converting, htmx polls `/app/documents` every 3 s, and
that list reads no stored result: the title and the number of open decisions of a finished job are
columns (`jobs.result_title`, `jobs.open_decisions`), set whenever `result_json` is assigned (a
SQLAlchemy set event in `web/db.py`), and filled in the first time the list sees a job from before
them. What the state of a finished job with nothing open reads of its result is stored the same way in
`jobs.state_facts` (`states.finished_facts`), so the list, the batch page, the course page and the
admin queue count name that state with `states.state_of` and load no result. A document whose facts say
it has something to word, or that has an outcome code, has its result read. Facts are read only by the
release that made them (`states.facts_stamp`: the pipeline and render versions). After a release that
raises either, an idle worker makes them again, from one minute after its start and the document last
opened or finished first (`Worker.renew_older_facts`; `older_facts_renewed` when it is through), so the
first list does not read every result. It works under the conditions of the older files ("The
finished file" below). A result of up to 256 KB (about 6 pages) is read in the web process, in about
10 ms, and a larger one in a confined child (`web/older_facts.py`). Only the facts are written, and
only if the row is as it was read. Left to the next view of a list, which makes them as before: a
document whose number of open decisions, title or facts this release would give otherwise, and facts
of a later release. `list_version` (from the
jobs' own columns) answers 204 when nothing changed, otherwise the whole list is swapped. Every link has
a stable id, so htmx puts focus back on the same link; the list is not a live region, but the tab title
follows it. Without JavaScript a link does the same.

The job page's own polls (`/jobs/{id}/status` and `/jobs/{id}/progress`) read no stored result either.
`jobs.result_json` and `jobs.html` are the two large columns (megabytes for a long document) and are
deferred on the model (`web/db.py`): reading a job loads neither, and the first use of one loads it,
inside the session. A detached row can't load them, so a route reads what it needs before its session
closes, and a query that needs them for every row, or a row handed out of its session, loads them with
the row (`db.LARGE_COLUMNS`). A waiting large file's bytes (`pending_uploads.content`) are deferred the
same way: only the page that reads its outline and the cutting of parts load them
(`routes.parts.owned_pending`, `content=True`). `jobs.html_version` (the render version written in the page's head, set
whenever `html` is assigned; NULL for no page, or for an older row, which `Job.has_html` fills in)
answers "is there a page" and "was it made by an older renderer" (`routes.jobs.current_file`,
`require_done`, `output.export_state`), and `jobs.open_decisions` answers the draft gate. Only a finished
job's state and summary read its result (`states.Facts.of`, `views.job_view`): a waiting, converting or
stopped job has none to read, even a retried one that still holds its earlier result.

Downloads are named after the title plus the start of the job id, so two versions of a handout never
overwrite each other.

## Usage events (`web/events.py`)

Server-side, content-free events answer the beta's questions (did each instructor
upload, review, download and mean to post it?) without cookies or scripts:
`signed_in`, `uploaded` (value: pages; code: a fingerprint), `reuploaded` (the same
file as an earlier upload of the same person; value: hours since), `finished` (code:
`done`, `failed:<error code>`; value: seconds since upload), `review_opened` (once per
visit of 30 minutes), `decision_made` (code: `single`, `group` or `structure` for an edit to the words, a heading, an added region or a page left out, `bulk` in older rows; value: fixes
changed), `decision_outcome` (beside each `decision_made`: what the write did, below),
`review_completed` (the first time no decision is left open; value: seconds
since it finished), `html_viewed` (once per visit), `downloaded` (code `open` or `done`:
whether decisions were still open), `download_format` (written with each `downloaded`; code `html`, `canvas`, `cartridge`, `docx` or `epub`, which the review record lists), and the two answers after a download, `will_post`
and `minutes_saved`. Each row is a user id, a name, a job id, a code and a number
(`events.make` refuses anything else; the column set is fixed by
`tests/test_web_content_schema.py`). The fingerprint is an HMAC of the file's SHA-256
under a key derived from `SESSION_SECRET`, salted with the user id and cut to 96 bits:
it matches that person's uploads of the same bytes and nothing else, and is never the
plain hash. "Delete now" clears it (`events.forget_upload`): the `uploaded` row stays
for the counts, but nothing derived from the deleted file does. A failing event is logged as `event_failed` and dropped; the action it
records carries on. The events of a review decision are written in its transaction.

`decision_outcome` (decision A15 of the accuracy round) records what each review write did
so production can count false flags per true flag, corrections nobody was asked for per
100 pages, and decisions per page, per release. It has no code; eight short columns, each
checked against a closed list by `events.make`, hold the element kind, the reason code
that put it in front of the reviewer (or `none`), the outcome (`kept`, `edited`,
`replaced`, `replaced_crop` and `replaced_reader` (the crop's or the page reader's other reading was taken), `rejected`, `removed`, `added`), the origin (`page` or `source`), what raised
it (a source of `core.triage.SOURCES`, or `browsing`), `single` or `group`, the write mode (`single`, `group`,
`structure`) and the release (the output's `pipeline_version`). The value is the signed
count. `web/outcomes.py` works out the rows from a write (the rules are in its docstring)
and keeps them in the write's `ReviewEdit`, so Undo writes them again negated and the
sums are the decisions that stand. Every review route calls it: one decision, a heading
or page group, bulk accept, the Symbols screen, "Accept the clean tables", a table cell
read, the page tools and Undo. Carried decisions record nothing. Nothing typed, no element
id and no page number is stored. `events.outcome_cells(release)` is the one reader: counts
per lane (`events.LANES`) and for all lanes, without admin accounts, and a cell drawing on
fewer than 5 accounts or 10 documents, or with one account giving more than half its
decisions or pages, is withheld (with the next smallest lane when it is the only one).
Flags count in false flags per true flag only when `events.SOURCE_CLASSES` names their source
a doubt source; a rule source counts on its own line; any other is "not classified".
`events.SOURCE_CLASSES` and `events.SOURCES` are made from the one table of sources,
`core.triage.SOURCES` (below), and the source of a row is the first source the flagged fix
names (`Fix.sources`).
`readablestem ops accuracy` prints it by release (`events.outcome_releases`), and
`readablestem ops lookup` shows one account's three figures (docs/operations.md).

`/admin` counts them per UTC day (last 28 days) and per pseudonymous person (`u-` and
the start of the random user id, never an email). Events are deleted after 400 days by
the hourly purge, and with their user (docs/operations.md, "Usage events").
`EVENTS_ENABLED=false` writes nothing (and turns the questions off).

## After a download (`web/feedback.py`)

`_after_download.html`, for the owner only, asks two optional questions: whether they will post the
document, and how many minutes it saved (a whole number up to 2000). It is under the draft link while
decisions are open and at the end of `_job_ready.html` once there are none. The questions are in the
page but hidden (`data-after-download`) until a download link is used; without JavaScript they show on
the next visit, once the server has recorded the download. Answers are stored as `will_post` and
`minutes_saved` events, once for each document (a second answer keeps the first). An error shows on
`/jobs/{id}/feedback` with what was typed kept.

## One word for one concept (`web/strings.py`)

Every screen, message, export and email uses one word for each concept. Labels and terms that more
than one template or module says are in `web/strings.py` (the `strings` global in templates), and its
docstring is the list of words with the reason for each. DESIGN.md has the voice. What a reviewer of a
change should look for:

- **check** is only an automatic check the tool ran; what a person may look at is an **item**.
- **part** is only a page range of a large upload.
- **post** puts the finished file where students get it; **share** gives named people access here.
- **sample** is the practice document in the app; **demo** is the public page.
- **document**, never "job", in anything a person reads. Names in code stay.
- **the model**, with no maker's name: the provider is configurable. Where a page must say who
  receives the pictures, it reads the name from the settings (`web/recipients.py`).
- **picture**, never "image", for what is shown in place of content that was not converted
  (`strings.KEEP_AS_IMAGE`, a name kept from before).

Words that already have one home stay there: `web/states.py`, `web/signin_words.py`, `web/exam.py`,
`web/messages.py`, `web/quota.py` (`allowance_phrase`, `PAGES_RULE`) and `web/dates.py`. The wording is
not tested; the route tests look for what each control does.

## Times

Every time in the page body is a `<time datetime="...Z">` element written by the `utc`
template filter, saying the time in UTC ("Oct 9, 2026, 23:32 UTC"); `app.js` rewrites it
in the reader's time zone with how far away it is ("Fri, Oct 9, 6:32 PM CDT (in 23
hours)"), also in lists swapped in by htmx (a mutation observer looks only at the nodes that
were inserted, not at the whole page again). Without JavaScript the UTC text stays (UX
review MF16). The `utc_text` filter is the plain text, for titles and attributes.

A day with no time of day is written by one function, `web.dates.format_day` (the `day` template
filter): "October 9, 2026", or "Oct 9, 2026" with `'short'`, from a date, a time (put in UTC
first) or an ISO date. It is used for the day a version was made, a policy's date,
the offices summary's "Facts as they were on ...", the admin page's day columns, and a quota's reset time (`format_time`, "00:00 UTC"). The pipeline's
About-this-document date uses the same words (`checked_words.long_date`). Left as they were on
purpose: the operator console and `ops` reports (ISO days, for sorting and pasting), machine
`datetime` attributes and `<input type="date">` limits.

## Courses and notation (`web/routes/courses.py`, `web/notation.py`)

The pipeline side is in docs/steps.md "Course notation" and docs/layout.md "Bold letters in prose".
Every form is a plain POST with the CSRF token and an error summary linked to the field.

- **Courses** (`/courses`). A name is one line of up to 200 characters, not the same as another of the
  person's courses (ignoring case); up to 50 courses. A course's page has its notation, its documents,
  the people it is shared with ("Course grants" above), renaming and deleting.
- **Symbols.** Typed in any form `core.notation.canonical_symbol` understands ("bold d", `\mathbf{d}`,
  the styled letter, "v with an arrow"); all of them are one entry, one for each symbol in a course,
  up to 200. The meaning is one of vector, matrix, set, operator, constant, unit or something else. The
  note (up to 200 characters) is for the instructor and never sent to a model. A letter also listed
  plain is no evidence of a lost bold, so a course that writes a letter both ways lists both.
- **Deleting and removing** ask first, each on its own page (WCAG 3.3.4): a course needs
  `confirm=yes`. Documents converted for a deleted course keep their results and lose only the link
  (`jobs.course_id` set to NULL).
- **Upload.** With courses, the form offers one. The choice must be one of the person's, checked after
  the CSRF token and before the PDF is opened; otherwise nothing is uploaded or counted. The form and
  the course pages say from one place (`recipients.notation_words`) that the course's symbols and
  meanings go to the model provider with each equation, at most `MAX_CONTEXT_ENTRIES` (24) with each,
  and that the notes do not.
- **What a document was read with.** The worker keeps the symbols it handed the pipeline with the
  finished result (`DocumentResult.notation_applied`, `notation.applied_record`): an empty list when
  the course had none then, nothing for a document with no course or from before it was kept. The job
  page lists them (`_job_course.html`) to the owner and to a reviewer (`views.audience_of`), never to a
  reader or in the student file. A document with no record is never filled in from the course as it is
  now. The record is content: deleted with the job, never logged.
- **Suggestions** (`_notation_suggestions.html`). The course page (its five latest finished documents)
  and a finished job's page list notation the documents use that the course does not have
  (`pipeline/notation_suggest.py`: style commands in the LaTeX of the equations used, and styled
  letters in the PDF's text), up to 40, each with a guessed meaning. Nothing is added until the
  instructor checks symbols and posts them (`/courses/{id}/suggestions`); the offer is worked out again
  on the server, so only symbols the documents use are taken. They are saved with source "document".
  Of a stored result only the few fields that say it are read (`notation_suggest.used_in`), and the
  web process keeps the symbols of each document in memory (`notation.USED`: at most 1 MB, 10
  minutes after they were last asked for) by the document's attempt, `result_version`,
  `output_version`, `html_stale` and `html_version`, so any change of the result is read again. They
  are looked up only for a course the request may see, and leave with the document as drafts do.
  Macros in a LaTeX source are not seen, because the PDF holds the expanded symbols.
- **Worker.** `notation.conversion_options` loads the course's symbols when the job runs, so a symbol
  added while it waits is used.
- **Review screen.** For an equation with a letter the course lists, the card says what the course
  says, and whether that was the reason for the decision. After an answer that settles a styled letter
  the course doesn't have, the notice offers to remember it (`_remember_notation.html`). Nothing waits
  on it. The POST checks that the job and the course are the person's and that the course is the
  job's, and adds the symbol with source "review".

Course names, symbols and notes are user content. A person a document is shared with to review sees
the course's name and the symbols the document was read with, never the notes. They are logged only as
ids and counts (`course_created`, `course_renamed`, `course_deleted`, `notation_added` with its source,
`notation_changed`, `notation_removed`), sent to a model only as the fenced course notation block, and
erased with the user (`ops.retention.erase_user`).

## Revised versions (`web/carry.py`)

An instructor who fixes a typo and uploads the PDF again should not decide the same
equations twice. The job page's `#settings` links to `GET /app?revises=<job id>`,
the ordinary upload form with a hidden `revises` field (and the earlier document's course and
exam choice as its starting values); `POST /jobs` accepts the field only for a finished,
still-kept document of the same person (else the form comes back with "was not found", status
400, and nothing is queued). The new job stores `jobs.revises_job_id`. Nothing else about the
upload changes: its pages count against the daily quota like any other conversion.

**Only the changed pages are asked for** (from 2027-01-04, `step_cache.ANSWERS_KEPT_FROM`), whether or
not the upload says that it is a new version. A page question the new job has no answer to is looked
for in the same person's other documents that are finished, still kept and not the sample
(`DbStepCache._in_other_documents`; the newest answer wins; never another person's, nor a shared
document's, and never a copy: only the document that asked gives its answer on). The question is the page's picture and text with everything else that is sent, so a
page that looks different in any way, a new printed page number included, is asked. An answer found is
copied to the new job and leaves with it. It costs the job, the person's day and the service's day
nothing, and is not in the job's call count or its `job_calls`. "Read again" looks only in its own
document. The log line `steps_reused` counts such answers in `from_other_documents`.

**The same file again is read afresh.** When one of the person's kept documents, finished or still
converting, was made from exactly the bytes that were uploaded now, no other document is looked in for the whole conversion
(`DbStepCache._same_file_kept`: the stored uploads are compared in the database, once a conversion).
A person who got a bad reading can so ask for another one by uploading the file again while its
document is still here: without it, a corrected version's own readings are used like any other document's. A Word or
PowerPoint file is stored as the PDF made from it, which differs each time, so it counts
as a corrected file; so do other pages cut from the same large file.

When the new job has been converted, the worker (`Worker._carry_decisions`, in the same
transaction that stores the result) reads the earlier version's result and crops, if it is
still the owner's, finished and not past its deletion time, and carries the decisions over
(`carry.carry_decisions`). If it is not (the owner deleted it, or the purge did, while the new
one waited or converted), the worker uses the snapshot the upload took (below). The live row is
used whenever it is there: it may hold decisions made after the upload.

- An item is **the same item** only if its kind and content fingerprint are equal: for an
  equation, figure or table the SHA-256 of its crop, plus an equation's display mode and a
  figure's caption (the alt text is written for it); for a heading its words (case and
  spacing ignored), size and weight. One pixel of difference is a different item, and a
  changed item never inherits a decision. The fingerprint is the one stable ids are made
  from (`core.uid.fingerprint`, "Stable ids" below), given the crop.
- **Position** chooses among items with one fingerprint (a small figure repeated on every
  page): the nearest pairs (page first, then place on the page) are matched first, one earlier
  item to one new item. It also finds the items that **changed**: a decided earlier item with
  no match, and a new item waiting for a decision at least half inside its box, are reported
  as "changed, decide again".
- A person's decision is carried, the tool's own acceptance is not. An *accept* is carried
  only if the tool proposes the same thing again; an *edit* or a *rejection* belongs to the
  picture and is carried either way. A heading level is carried only if the output would still
  write that level there (`review.heading_level_written`). Whatever is not carried stays
  waiting, and says why in the report: `suggestion_changed` (same picture, another proposal),
  `changed`, `new` (waiting, nothing like it before) and `removed` (an earlier decision whose
  item is gone).

The HTML file is made again with the carried decisions; each carried decision is a
`ReviewEdit` with action `carried` and no write number (so Undo never takes back a whole
carry, and usage counts show `review:carried`). The report is `jobs.carried_json`: element
ids and counts, and the earlier file's name for the owner's page; no text of the document.
The job page's `#carry` section (`_job_carry.html`) says how many decisions were carried
over, how many items changed or are new, and links to the first that needs a decision; the review screen marks a decision it carried. The section names the earlier file and does not link
to it, so it stays true when that document is gone. It says that nothing was copied only
when no snapshot could be taken (an upload made before snapshots, or an earlier version that
could not be read) and the earlier document was gone.

**The snapshot at upload (`web/carry_snapshot.py`).** When `POST /jobs` stores a revised
version, `intake.store_job` writes out what carry-over reads of the earlier version, under the
check the upload already makes (the person's own, finished, kept, not the sample), and stores
it with the new job as a `blobs` row of kind `carry` (zlib JSON). It holds the earlier result's
elements and fixes (pages left out included; no HTML, notices or stats), the SHA-256 of each
crop in place of the crop (a fingerprint is all carry-over uses of one; only the pictures and
equations added by hand keep their bytes, because they are copied onto the new file), the
structural review edits, a digest of how each region carry-over compares looked in the earlier
PDF (so "this page looks the same" can be answered without that PDF; one child process draws
them all, `page_images.region_looks`, each with the time and the memory cap of a review image), and the earlier file's
name. Nothing about the earlier document's deletion time is changed by taking it. If it cannot
be taken the upload goes through as before. The worker removes it in the same transaction as
the carry (`carry_snapshot.peek`), whether or not anything carried; every deletion of a job
(`ops.retention.delete_jobs`: owner delete, purge, account erasure) deletes all its blobs, so
it goes with the job too. A job that fails keeps it until the job is deleted. It counts in the
person's stored bytes like any blob.

**Edits that are not decisions (`web/carry_edits.py`).** The review screen also changes what no
fix covers: the words of a paragraph, a paragraph made a heading, a paragraph made a sidebar
or a quotation, a paragraph left out, a picture or an equation added by hand, a picture described in words, a page left out. They are carried by the same rule,
onto an item that is **unchanged**, and never onto changed content; the worker does it in this
order (`Worker._carry_decisions`): words, headings and added items, then the decisions, then
the pages left out. The earlier version is read with its omitted pages put back, so a decision
made before a page was left out is found.

- **Words, headings, roles and paragraphs left out** are found by what the item said before the edits: the earlier
  version's `ReviewEdit` rows (`edit_text`, `make_heading`) are walked back from the result as it
  stands, so an edit that was undone is not carried and two edits in a row are one. The new
  file's item must say the same words (case and spacing aside, the content fingerprint of
  `core/uid.py`, where an inline equation counts by place and not by its id), be of the same
  kind, size and weight, and be told from a twin by place only when both files have the same
  number of them.
  The inline equations in the text must be the same pictures in the same order, or the words
  are left alone. The edit is made by the review's own functions (`page_edits.edit_text`,
  `make_heading`), so a level the outline would now change is refused and nothing is left half
  done. A role is carried the same way (`set_role` rows, `carry_edits.role_edit`): the latest
  one whose result is the role the paragraph has now, which is also how a cleared role ("Not a
  quotation" on what a Word file had as one) is carried, and the new file's paragraph must say
  the same words. A role that was undone is not carried. If the new file already has that role
  nothing is changed and it counts as carried. Words, a heading, a role and "left out" are four
  kinds of change: a paragraph that had two of them is two carried changes, or two listed as not
  made again (`_apply_words` returns each kind it made), never one.
- **Pictures and equations added by hand** come back only on the same page, where the region
  looks exactly as it did (both PDFs drawn the same way and compared; a file that is the same
  bytes needs no drawing; the worker draws and compares before the store's transaction, its
  lease kept meanwhile, `worker.Worker._compare_ahead`), and where the tool has not found something new in that place (a
  caption that was there before does not count). The equation keeps its read and what was
  decided about it.
- **A description in words** travels with the rejection it belongs to
  (`carry._put_decision`), onto the same picture only.
- **A page left out** is left out again only when it looks exactly as it did; a blank page
  is told apart from another blank page by that, not by its number alone.

What was not carried is counted (`edits_dropped`) and listed by name and page (`edits_not_applied` in `carried_json`, the
words in `carry.NOT_REAPPLIED_WORDS`). An equation read again and a
page operation that has no carry (a picture added, an equation
marked or given back to the text) are listed there when they are not made again, so nothing a
person did disappears silently; an equation read again is never made again (the new file has
the tool's own reading) and one that was undone is not listed. What was carried is a `carried` `ReviewEdit` with the kind in its `after`
(`carried_edit`), shown on the record. A document **tried again** is the same file, so the
comparison needs no drawing; a picture added by hand on a page the tool could not read before
is not added a second time once the tool reads it. Any failure leaves the result as the
pipeline made it (a copy of it is put back).

## Stable ids (`core/uid.py`)

An element's id (`p3-e12`) is its place on its page, so a paragraph added above it renames
it and everything after it on the page. Its **uid** (`u1-` and 16 hex digits) is made from
what it is: a SHA-256 of the version, the page (the whole document for a LaTeX source, which
has no pages of its own), the element's content fingerprint (its kind and words with case and
spacing folded, and per kind a heading's size and weight, an equation's display mode and
printed number, a figure's caption and own alt text, a table's caption and cells; never its
box, its order or the ids of the equations inside it) and its place among the elements of
that page with the same fingerprint. Two elements of one document never share a uid, and a
uid holds no text of the document, so it is safe in an address or a log line. Two identical
items on a page (the same formula twice) are told apart by order; removing the later one
leaves the earlier its uid.

Uids are computed from the result whenever they are needed (`uid.assign`): nothing stored
changes, so a result stored before they existed has them, and decisions, crops and review
rows stay keyed by the positional id, which is also the label people see. The routes that
take an element id in their address (`crops`, `regions`, `review/{element_id}` and its
`check`, `edit`, `read-cell`, and `?item=` on the review screen) take a uid too; one that
names no element is a 404 (on the review screen, the first open decision), never the element
nearest to it. The version is in the prefix: when the fingerprint changes, the next version
is added beside the old one, and a uid of any earlier version still resolves to its element
(`Uids.aliases`). A reviewer's edit to an element's words or kind gives it the uid of what it
now says; its positional id still names it.

## The review record (`web/record.py`, `web/routes/record.py`)

For the person's accessibility office. `GET /jobs/{id}/record` is a page made to print, and
`GET /jobs/{id}/record.csv` has the same facts as one table. Both need access `view`, are made on
request from what is stored, and change nothing: no deletion clock restarts, unlike a download. If a
review write left the HTML out of date it is made again first, because the record lists that file's
checks. The job page links to both in the fold `#record`.

It lists the document and its version, what the tool did, every review decision (a `ReviewEdit` row:
when, the item, its page, what the tool had, what the decision changed from and to
(`record.change_detail`), by whom), the decisions still open, what is shown as a picture and why, the
structure checks, **what was not checked**, what the owner set, and blank lines for the office to
sign.

- *Decisions and changes to pages* are counted apart (`Record.count_line`, `record.PAGE_CHANGES`):
  changed words, a heading made, a picture added or a page left out is not a decision. Clean tables
  accepted together and a cell read by the model are marked in the `ReviewEdit`'s `after`
  (`review.BULK_KEY`, `MODEL_READ_KEY`). What was carried over from an earlier version says so.
- *Who* is "you" for the person reading. Another person has a name, and the owner, who shared by
  address, sees the address when there is none (`shares.names_of`). The owner's CSV gives the owner's
  address; any other person's CSV has no "by" column, so no address reaches a file someone else
  downloads.
- *Not checked* is five fixed facts (no screen reader testing, the axe test not run on the document,
  meaning not checked, not tried in a course site, the PDF itself out of scope) plus counts from the
  result: what the tool accepted without a person, what is open, and what is a picture.
- *Links.* An item leads to its place on the review screen for someone who may review, and is plain
  words for someone who may only view, since the screen refuses them.
- *What it cost.* The owner sees what the conversion cost (`#settled-cost`), which is not printed.

It is a record and not a verdict: it opens by saying it does not state that the document meets any
standard or law, and neither the page nor the CSV claims that anywhere (`tests/test_web_record.py`).
It goes when the document goes, and says so. CSV cells that start like a formula (`=`, `+`, `-`, `@`)
get a quote in front, and the file starts with a byte order mark so Excel reads non-English letters
right. Its columns are `section, item, page, tool_had, decision, by, when_utc, detail`; the sections
are `document`, `summary`, `decision`, `open`, `not_converted`, `check`, `not_checked` and `handled`.
`docs/vendor-information.md` is the matching sheet for a procurement office, and
`/for-accessibility-offices` the site's page for one: change the sheet and that page together.

## Listen as a student (`pipeline/listening.py`, `web/listen.py`, `routes/listen.py`, `static/listen.js`)

`GET /jobs/{id}/listen` (access `view`; a stranger gets the same 404 as for a made-up id) and
`GET /demo/listen` (public, the stored demo) show roughly what a screen reader will say: a **listening
transcript** and an optional player (`_listen_player.html`).

- **The transcript** is built on the server from the final HTML in reading order, with no model call.
  An equation is spoken by the same rules as on the review screen: the stored reading when the job
  has one, else `pipeline.speech` on the MathML. A reading that looks like LaTeX is never used
  (`listen.speakable`). Role words are plain words from `web/messages.py` (`KIND_LABELS`,
  `LISTEN_LABELS`), never ARIA names. The contents list is navigation, so it is not announced as a
  collapsed section. It is plain text in the page, so it works without JavaScript and in a browser
  that can't speak.
- **Before the lesson.** The page title, language, skip link and an unnamed landmark that opens the
  content are marked `Item.before` by `listen._before_the_lesson`, from the items' kinds and never
  from their words. They are folded, and Play starts at the first item after them
  (`data-listen-lesson`), else at the first heading. The demo starts at its
  title: what its file says about the demo itself comes last (`routes.listen._demo_items`).
- **Kept for each result version** in memory (`listen.CACHE`, at most 16 MB and for ten minutes; the key
  also holds a digest of the HTML), and dropped when the document is deleted. Nothing is stored in the
  database, logged, or put in an exported file.
- **What listen.js reads.** Each item is `#item-N` with `data-listen-item`, `data-listen-id`,
  `data-kinds` and `data-say`; the script reads these and `data-listen-*`, never the words on the page.
  The index (headings, equations, pages) is plain links; the filter needs the script.
- **The item beside the transcript.** In a window 64rem or wider a second column
  (`data-listen-thing-panel`) draws the selected equation, a table's first 40 rows, or a picture, from
  the item's `<template data-listen-thing>`. It is `aria-hidden`, never takes focus and is not a live
  region, so a screen reader hears the item once. No picture is copied into the page, which would hold
  Play back until all of them had arrived: each is loaded when its item is chosen, from
  `/jobs/{id}/crops/{element id}.png` with the `size` that gives the student page's own picture, which
  the same people may open, or for the demo from `/demo/pictures/{element id}`. A narrower window has no such column, because the item would become a second scroll
  area in a short window. Each item links to its place on the student page (`Item.anchor`); the demo
  has none.
- **The player** uses the browser's Web Speech API and is hidden until the script finds it. Play,
  Previous and Next stay in view; in a window 32rem tall or shorter only that bar does. The rest is
  under "More controls". While the filter is on, playing moves through the items shown. The transport's
  measured height is `--listen-sticky`, also the page's `scroll-padding-top`, so a focused link is
  never under it. The keys (`p`, `s` or Esc, `[`, `]`, `h`, `e`) work only while focus is in the page's
  content, never with a modifier. The status line says only what the person did, never each item, and
  the player never moves focus, so it doesn't fight a screen reader.
- **The place** is an item id made from the element it came from (`Item.ref`), never a count, so it is
  the same on every load of a result. Place, speed, voice and switches are in `localStorage` under
  `readablestem.listen:<job>:<version>`: ids and settings only, for at most 20 documents, and a new
  version replaces the older entry. An id that is gone falls back to the nearest earlier item still
  there. A browser with storage blocked plays with no memory.
- **Privacy.** A voice with `localService === true` is the default and speaks at once. With an online
  voice (not local, and named as a network voice) or one not known (not local and nothing more said,
  such as Firefox's on Linux) the first Play asks in words, and the second press is the answer, kept
  for the visit. No other button answers it. The sentences are in `WORDS` at the top of
  `static/listen.js`.
- **Where it is offered.** The job page, beside the student page; the review's done panel; the demo;
  `/help/posting#listen`. `_hear.html` puts a "Play" button (the review screen) or "Hear this" (the list view, accept many) beside an equation (the proposal's
  reading, then how the PDF's text reads, `speech_diff.read_text_layer`; only the proposal when
  `listen.text_layer_unknown`), a figure's description or a heading (`listen.hear_for`), in both review
  views and on accept many. It shares the script and keeps no place.
- **Tests.** `tests/test_web_listen.py`, `tests/test_web_listen_routes.py`,
  `tests/test_web_listen_browser.py` (a stubbed `speechSynthesis`), and the keyboard walk in
  `tests/test_web_keyboard_browser.py`.

## Spend cap (`web/spend.py`)

`DbSpendGuard(factory, cap_usd, open_cap_usd=...)` implements `core.budget.SpendGuard` on `spend_days`
(one row per UTC day). A reservation is a single conditional UPDATE:

```sql
UPDATE spend_days SET held_usd = held_usd + :a
WHERE day = :d AND spent_usd + held_usd + :a <= :cap
```

No row updated means `BudgetExceeded("daily")`. When the UPDATE finds no row and this
process has not seen the day's row yet, the row is created with an insert-ignore (`ON
CONFLICT DO NOTHING`, on SQLite and Postgres) and the UPDATE runs once more; after that a
reservation and a settlement are one UPDATE each, where each used to be an insert-ignore
and an UPDATE (a model call now costs four UPDATEs on the two rows it touches, the day's and
the job's, instead of four and two inserts). Settling moves the hold to `spent_usd` on the
day it was reserved. The Postgres test runs 20 threads against the
cap and checks it is never exceeded. If a process dies between reserve and settle, its
hold stays until the day ends: the cap errs on the side of spending less.

**The open pool.** Jobs of open-tier accounts (and their review reads) also draw on
`OPEN_TIER_DAILY_SPEND_CAP_USD`, the part of the day that strangers may use. It is two more
columns of the same row, `open_spent_usd` and `open_held_usd`, changed by the same
statements as the totals:

```sql
UPDATE spend_days SET held_usd = held_usd + :a, open_held_usd = open_held_usd + :a
WHERE day = :d AND spent_usd + held_usd + :a <= :cap
  AND open_spent_usd + open_held_usd + :a <= :open_cap
```

One open-tier account may use at most `OPEN_TIER_USER_DAILY_SPEND_CAP_USD` of the pool: its
`quota_days.spent_usd` plus its rows in `spend_holds`, read after the UPDATE and in its
transaction, which holds the day's row, so parallel reservations cannot pass it together.

A reservation for the pool must fit both, so the pool is inside the daily cap and open spend
counts toward it: the instructors' budget can lose at most the pool to strangers, and the day
can never pass the cap. Settling releases and counts in both pairs of columns, and a
reservation remembers its day and pool, so a call that straddles midnight, or is settled
through another view, still releases the right numbers. A refusal for the pool is
`PoolExhausted`, a `BudgetExceeded("daily")` to everything that handles one (a job stopped
by it has the code `budget_daily` and "Try again" works the next day); it is raised when the
daily cap alone would have allowed the hold. The "no row yet" rule above is unchanged and
holds for pool reservations too (`tests/test_web_open_spend.py` pins the statement sequence
and the first-row race that "Spend guard: never refuse a hold because of a cached 'day row
exists'" fixed; `tests/test_web_postgres.py` runs 20 threads). `DbSpendGuard.pooled("open")`
is the view a job's budget is given; the worker reads the owner's tier once per attempt
(`_start_attempt`), `reread.read_budget` once per read. The worker also treats the pool like
the day for claiming: while less than one call's worth is left in it, open-tier owners' jobs
are not claimed. Without `open_cap_usd` (tests, the command line) the pool's spend is
recorded and never refuses.

**Spend per person.** `scoped(pool, job_id, user_id)` records the owner on each hold
(`spend_holds.user_id`, no foreign key) and the settlement adds the actual cost to the owner's
`quota_days.spent_usd` for the day the hold was made, in the same transaction as the global
`spend_days` update, whether the hold was still there or had been given back. It is kept as long
as the `quota_days` row (until the person is erased) and shown on `/admin` by pseudonym. If the
owner was erased while the call ran, the person's row cannot be made (its foreign key) and the cost
counts in `spend_days` only. Spend settled before this existed has no person.

**Holds do not outlive their process** (`spend_holds`). Every hold is also a row (id, day, amount,
pool flag, job id, attempt, user id, time) written in the same transaction as the hold, and the settlement deletes it
first; whichever statement deletes a row is the one that releases its amount, so a hold is given
back once however many settle or release it, and a late settlement of a released hold counts its
spend and releases nothing. `DbSpendGuard.release_holds` gives back holds by job attempt (the worker calls it
when a lease runs out and requeues or fails the job, and when an attempt ends; only the named
attempt's holds go, so the cleanup of an attempt that overran its lease cannot release the holds of
the attempt that took the job over; a hold with no attempt, made before the column or by a re-read,
goes by age) and by age (at
start-up and in the hourly backstop: older than the longest job may run plus two leases). A released
hold counts no spend: if the dead call was billed, the provider's own monthly limit is the cover. The
job row's own `cost_usd` keeps counting what the attempt before held, so job caps stay conservative,
until that attempt settles the call: then the price replaces the hold on the row, whichever attempt has the
job by now (*Shutdown* below). For a killed process that never comes. A model call now costs one more INSERT to hold and a SELECT and a DELETE to settle;
`tests/test_web_spend_holds.py` pins the crash, the lease, the start-up and the race.

## Worker (`web/worker.py`)

Two threads (`Workers`; one with `CONVERSIONS_AT_ONCE=1`) started and stopped with the app's lifespan
when `RUN_WORKER=true` (the default), each converting one job at a time: a conversion mostly waits for
the model. Several workers on one database are safe: claims are made one at a time, a job is claimed by
one conditional UPDATE (`WHERE status = 'queued'`, after `SELECT ... FOR UPDATE SKIP LOCKED` on
Postgres), so a job goes to one of them, and a job whose worker died is requeued when its lease runs
out, whichever worker notices first.

- **Claiming.** Fewest attempts first, so a retried job goes behind fresh ones; within
  that, people take turns (`web/fair_queue.py`): the owner whose latest job started
  longest ago goes first (someone never served, first of all), then oldest, then id. One
  person's ten documents never keep another person's one waiting behind all ten, and a
  person alone is served oldest first as before. The caps, retries and attempt limits are
  untouched. The queue position on the job page ("2 documents ahead of yours",
  `views.queue_ahead`) replays the same claims, also skipping the jobs of people no
  longer allowed. Postgres: `SELECT ... FOR UPDATE SKIP LOCKED` then an UPDATE in the same
  transaction. SQLite: a conditional UPDATE (`WHERE status = 'queued'`) whose rowcount
  says who won. A claim waits for any other claim to end (an advisory lock on Postgres, the write
  lock on SQLite), so what it read of the running jobs and today's money still holds when it takes
  one, and it asks for no second connection meanwhile. Jobs of people no longer on the allowlist are not claimed; removing
  someone also fails their queued and running jobs with `access_removed`.
- **Beside a running job.** A queued job starts beside a running one under four conditions
  (`fair_queue.beside`, `spend.DbSpendGuard.short_of`, `free_memory.free_bytes`); with nothing
  running the rule above is the whole rule. *Length:* at most one long document (over 20 pages) at a time, so the other place is there for
  short ones; a short one may pass a second long one, which is first in line when the first ends.
  *A LaTeX file* of at most 10 pages (`fair_queue.LATEX_BESIDE_PAGES`; the pages are estimated from the length of its
  text) may convert beside a PDF. A longer one converts alone, and no job passes it: LaTeXML has two
  minutes by the clock, and on a machine with one processor a document beside it takes half of that or more.
  Two LaTeX files never convert together, because LaTeXML runs once at a time on the machine and the second would
  only hold a place. *A Word file read from the file itself* converts alone, and no job passes it: the limit on its
  sandbox's tasks counts the service's threads (docs/security.md), so a second document starting beside it could leave
  pandoc no room for its own. LaTeXML starts no process, so nothing beside a LaTeX file can do that to it.
  *Money:* under each limit the two share (the day; the pool, for two new accounts; the
  person's share, for two documents of one new account), what both may still need must be free: for
  each its pages at twice the planning price and one call's reservation, and once the reservations of
  the calls the other may have in flight, never more than their own caps. Nothing is reserved by
  that: the caps bind each call as before. A job that does not fit stays queued and its need stays set aside, so a job
  behind it starts only if there is money for it too. So when little is left of a day documents go one
  at a time, and two documents of one new account ($1 a day) nearly always do.
  *Memory:* 5 GB must be free, room for both at their peak and for the uploads meanwhile
  (deploy-railway.md, "Memory, CPU and request size"). With less, or when it cannot be read, nobody
  starts beside the running one; every poll looks again. The job page works out neither money nor
  memory: when a document that could start beside the running one still waits after 6 s
  (`fair_queue.HELD_BACK_AFTER`), the places and the waits it gives are those of one at a time.
- **Idle polls.** Every `WORKER_POLL_S` (2 s) the loop does one read: is a job queued
  (the claimable kind) or has a running job's lease run out (`Worker.pending`). With
  neither it goes back to sleep, with no write, no spend snapshot and no claim attempt
  (it used to be two UPDATEs and two SELECTs in three transactions, about 130,000
  transactions and 86,000 writes a day on an idle server). Only when a lease has run out are
  the requeue UPDATEs run, and the daily budget is looked at only when a job waits.
  From ten minutes after a start, an idle turn of the first worker also makes one file that an older renderer made
  again (`Worker.remake_older`, "The finished file" below), until none is left; from then on that
  costs nothing. From one minute after a start it also renews what the lists read of one document
  (`Worker.renew_older_facts`, "My documents"), so where both are left they take turns.
- **Daily budget spent.** While less than the largest single model call is left under
  the daily cap (the same threshold as the upload gate), the worker claims nothing and
  logs `claims_paused` once (`claims_resumed` when it starts again). Queued jobs wait,
  and their page says so ("Today's conversion budget has been used up ... starts then"),
  instead of running into a document with every element "not converted".
- **Leases.** A claimed job gets `lease_until = now + 120 s`. The conversion runs on its
  own thread; the worker thread waits for it and extends the lease every 40 s, and each
  progress callback extends it too. Before each claim the worker requeues RUNNING jobs
  whose lease ran out; after 3 attempts a job is failed with `lease_expired` instead.
  On shutdown (`Worker.stop`) the running conversion is cancelled and its lease ended at
  once, so another instance requeues the job straight away.
- **Time limit.** `JOB_BASE_S + JOB_PER_PAGE_S * pages` (180 s + 30 s per page; constants in
  `web/worker.py`, not settings yet), plus the longest one call may take for each step that is on
  whose calls may take minutes: the page reader (297 s), its close-ups (230 s) and the second look
  (230 s). They follow one another, so no single call can outlast its job: one page has about 12
  minutes, 100 pages have 62. A call's limit holds for its whole answer, also when the provider only
  keeps the connection alive (`models.anthropic_client._AnswerLimit`): its page takes the way of any
  timed-out call, and a call left over from a deleted job ends by then too. A 100-page
  document of the repository's own fixtures converted in 31 s (fake models, one CPU) and in
  193 s with a simulated 2 s of model latency a call (8 at once), so the limit is 16 times
  the slower figure (2026-11-03). Past it the
  worker stops extending the lease, cancels the conversion, fails the job with `timeout`
  and goes on to the next job.
- **Cancellation.** When the job stops being this worker's (the user pressed "Delete
  now", retention purged it, or another worker requeued it after a lost lease) the
  conversion is cancelled. The job budget checks ownership in the database before every
  spend reservation, so no further crop or nearby text is sent to the model; the
  heartbeat and the progress callback check it too. Cancellation raises
  `worker.JobCancelled`, a `BudgetExceeded` with scope `cancelled`, so the model client
  sends nothing and `convert_pdf` cancels its queued steps; the progress callback's
  exception aborts the run. Model calls already in flight finish. The outcome is
  "discarded", not a failure.
- **Running.** `converter(pdf_bytes, settings=..., client=client_factory(settings,
  budget), progress=...)`, where `budget` is a
  `JobBudget` over the daily `DbSpendGuard` with what is left of the job's caps
  (`worker.job_caps`: `MAX_USD_PER_JOB` and `MAX_MODEL_CALLS_PER_JOB`, lowered to the
  per-page allowances times the pages). The caps cover the job, not one attempt, and are
  enforced on the job's row: each reservation is one conditional UPDATE

  ```sql
  UPDATE jobs SET cost_usd = cost_usd + :a, model_calls = model_calls + 1
  WHERE id = :id AND status = 'running' AND attempts = :n
    AND cost_usd + :a <= :max_usd AND model_calls + 1 <= :max_calls
  ```

  which also checks ownership; settling replaces the hold with the actual cost. So
  `Job.cost_usd` is always current, and an attempt that dies mid-call leaves its holds
  counted rather than handing its spend to the retry. The end of a conversion adds nothing to the row that
  went through the budget, and never sets it to a total of its own: an attempt before it may settle a
  call meanwhile. A request of the second automated
  check (ADR 0005) holds dollars only: its UPDATE adds 0 to `model_calls` and does not
  test the call cap, so the checks never use the calls the steps need (the call caps
  were sized for those); they still count against `MAX_USD_PER_JOB`, the per-page
  dollar allowance and the daily cap. The defaults are
  `pipeline.run.convert_pdf` and `models.make_vision_client`; tests pass fakes to
  `create_app`.
- **Storing.** `result_json` (the `DocumentResult` without `html`), `html`, crops as
  `Blob(kind="crop")`, status `done` and an outcome code when the result is incomplete
  (below). Only if this worker still owns the job (same attempt, still running), so a
  job deleted or requeued meanwhile is not brought back. NUL characters (they occur in
  text extracted from PDFs, and Postgres refuses them) are removed first. If the write
  fails, a transient error (`OperationalError`) is retried once; after that the job is
  failed with `store_failed` instead of being left running, which would convert it
  again. The static HTML checks of the output travel in `result_json` as
  `html_checks` and are counted by `ops.aggregate` (`document check:<name>:<code>`).
  axe-core does not run in the hosted app (there is no browser in the image); it runs in
  CI and in the eval harness only.
- **Failure codes** (`Job.error_code`, shown on the job page with a plain explanation):

  | Code | Cause |
  |---|---|
  | `LayoutError.code` (e.g. `encrypted`, `unreadable`) | The layout step refused the PDF |
  | `budget_daily`, `budget_job_usd`, `budget_job_calls` | `BudgetExceeded` escaped the pipeline |
  | `handwritten`, `handwritten_no_text`, `scanned`, `scanned_ocr` | Every analyzed page was handwritten or scanned (`page_type.refusal_code` on the stored page types; the upload probe refuses these first when it can tell inside its allowance of path items, and the pages of such a job are given back). A result stored before page types: `scanned` when every page was only a picture of a page |
  | `too_complex` | A page needs more time or memory to read than a conversion has: the layout step's child process (open and render the pages, `layout._probe_pages`) passed its time limit (`PROBE_TIMEOUT_S` + `PROBE_PER_PAGE_S` per page after the first) or its 768 MB address-space cap (`PROBE_MEMORY_BYTES`) |
  | `no_content` | The result had no elements at all |
  | `model_not_configured` | The model client is misconfigured (no key for the selected provider): every job would fail the same way |
  | `access_removed` | The owner was removed from the allowlist |
  | `timeout` | The conversion ran past its time limit (or, in its child, its CPU limit) |
  | `conversion_crashed` | The conversion's child process died of a signal or exited without an answer (MuPDF aborting, a segfault). Failed at once, not retried; not offered "Try again" |
  | `result_too_large` | The conversion's answer was more than the web process takes: 400 MB in all, nearly all of it crops, which is about 100 photographed pages of 4 MB or 50 of 8 MB. Known only at the end, because a page's crop is cut after the page is read. The person is told to split the document; not offered "Try again" |
  | `conversion_unavailable` | The conversion's child could not start (an import failed, a library or the table model file is missing; exit status 1 or 72, or a "startup" error from it), or could not read a message the worker sent it (a "link" error, logged as `conversion_child_link_failed`). The service's fault, not the PDF's: logged at ERROR (`conversion_child_unavailable`, type only); offered "Try again"; a self-check at worker start (`conversion_child_check_ok` or `_failed`) says so early |
  | `conversion_interrupted` | The conversion's child was killed from outside twice (SIGKILL that this process did not send, SIGTERM, SIGHUP or SIGINT: the kernel's OOM killer with other work on the host using the memory, an operator, the host): the first kill is run once more (`conversion_child_retry`), so a job is not blamed on its PDF for another request's memory. The service's side, not the PDF's: offered "Try again" (bounded by `MAX_RETRIES_PER_JOB`), and the finished steps are kept for it |
  | `conversion_oom` | The conversion's child ran out of memory (`MemoryError` under its address-space cap), or the kernel's OOM killer took it on both runs (the cgroup's `oom_kill` counter in `memory.events` rose each time). Failed at once; not offered "Try again" |
  | `store_failed` | The result could not be written to the database |
  | `lease_expired` | The job was interrupted 3 times (since it was last tried again) |
  | `upload_missing` | The upload blob was gone |
  | `internal_error` | Anything else |

- **Live progress.** The converter's `ProgressEvent`s (`convert_pdf(stage_progress=)`:
  "layout", "pages" (a scan's pages read from their pictures), then "equations",
  "figures", "tables" with done and total, then "assemble", "compare" (the second look, with done and total) and "checks"; content-free;
  `job_page.current_stage` names the two stretches without an event of their own, "Putting the pages together" after the last page
  and "Building the HTML file" after the last item, so that a step is always in progress) are
  kept per stage and written to `jobs.progress_json` as
  `{"stages": {stage: event}}`: a stage seen for the first time or just finished at
  once, other updates at most every 2 s (`worker.PROGRESS_WRITE_S`), and only while
  this attempt owns the job (otherwise the next event raises `JobCancelled`). A failed
  write is logged (`progress_write_failed`) and skipped. A requeued job starts again with
  none. Only a converter that takes `stage_progress` gets it.
- **Outcome codes on finished jobs** (`worker.result_outcome`; status `done`, results
  available, but incomplete). They are gap notes of the job's state (`states.gaps_of`,
  words from `web/outcome.py`): the state is "Not finished" while the service or a
  limit left parts unread and a try is left, "Needs review" while any other decision is
  open, else "Partly converted". A note with nothing in it is not shown. `ops.aggregate` counts them as
  `job error:<code>`:

  | Code | Cause | What the user is told |
  |---|---|---|
  | `budget_daily` | The daily cap ran out part way | Note "Stopped early": N of M equations and figures not converted, originals kept; "Convert the missing items" after 00:00 UTC |
  | `budget_job_usd`, `budget_job_calls` | The job's own cap ran out | Note "Stopped early": split the PDF |
  | `model_unanswered` | The model service failed for some pages or items, however few | Note "Service outage": which pages the model did not read; "Convert the missing items" asks again for those only |
  | `pages_not_converted` | Pages kept as pictures, not converted (handwritten, scanned, or with drawings or writing nothing could be read from), or handwriting on typed pages kept as pictures | Note "Pages kept as pictures": which pages are handwritten, scanned or unread, or have handwriting on typed text; that the HTML keeps it (or each one) as a picture marked “Not converted”; that hidden text guessed from them was not used. No OCR advice |
  | `scanned_pages` | Jobs from before page types: some pages were only scanned images | The same sentence, for scanned pages |

  Which pages the service or a limit stopped is one question with one answer,
  `outcome.stopped_pages`, read from the stored result: the page reader's own record of each page
  (`image_pages.per_page`) and its notices, less the pages a person has since decided. The message,
  "Convert the missing items", the answers kept for the next try and the choice between an older
  file and a new one all ask it.

  A finished LaTeX source job with no code whose reader left words or pictures unread
  (`SourceReport.unread_words`, `unread_pictures`) has the note "Parts not read", with the
  counts and no words of the source. Converting again reads the same way, so the note offers
  no retry, and the job can still be shared (`states.FINAL_GAPS`, like pages kept as pictures).

### Trying a document again (`web/retry.py`, `web/step_cache.py`)

A finished document made at an older `PIPELINE_VERSION` than the code's is offered **"Convert it
again"** on its job page (owner only; `states.rerun_step`; WS10.15), through the same route and
form. It is a re-run, not a try after a failure: it uses no try (`jobs.retries` stays), no daily
pages and none of the page allowance, keeps the decisions made (the worker carries them over as
for a try), and has a spend cap of its own: `jobs.cap_base_usd` and `jobs.cap_base_calls` record
what the job had spent when the re-run began, and the caps (`worker.job_caps`, and the equation
read's budget in `web/reread.py`) count from there, so a document that used most of its cap the
first time can be read again. `jobs.rerun_version` records the version it was started for, so it
is offered once for each version. It is never offered where "Try again" or "Convert the missing
items" is, nor on a sample. The model's answers about whole pages stay with a document that finishes on or after
2027-01-04 (`step_cache.ANSWERS_KEPT_FROM`, the day the privacy page gives), so
the re-run asks only for a page whose question changed (its picture, its text, the prompt, the
model or the answer format), and "Convert the remaining pages" asks only for the pages not read
before. Its element steps are not kept (`forget_steps`) and are asked again. A reading that came out
badly comes back the same while its question is the same, also in a corrected version: uploading the
very same file as a new document, while the first is still here, reads it afresh ("Revised versions").

**A new run that does not finish.** A finished document that is converted again ("Convert it
again", "Convert the remaining pages", "Convert the missing items") keeps its result, crops,
file and decisions on the job until the new run stores its own, in one transaction
(`worker.Worker._write_result`). `jobs.before_run` holds what else the row said (the outcome
code, the finish time, the scanned pages box). A run that ends without a result goes through one
function, `retry.stop`, whatever ended it: a failure, the time limit, 3 lost leases, a cancel, or
access removed. It puts the job back to finished as it was, so every page and download works
again, and stores why and when in `jobs.unfinished_code` and `jobs.unfinished_at`. The owner's
status box then says that the new conversion did not finish and that the file is the one from
before it (`State.unfinished`), and the same button is offered. What was spent and the pages
counted stay. Asking again after a failure uses a try (after a cancel it does not), and a re-run
or a reading of the scanned pages counts its spend cap from the first unfinished run's start, so
the offer cannot be repeated without bound. While the new run waits or converts, the job shows as
waiting or converting and its old file is not served. A document's first conversion that fails is
stopped, as before.

A conversion can stop for reasons that are nobody's fault. The job page offers a button, not
a dead end:

| The document | The button | Why |
|---|---|---|
| Failed with `timeout`, `lease_expired`, `conversion_unavailable`, `conversion_interrupted`, `store_failed`, `internal_error`, `budget_daily` or `model_not_configured` ("Stopped: not caused by your file"), or with a code this version does not know ("Stopped", which names the step it stopped in) | "Try again (N left)" | Stopped by something that is not about the file, or not known to be. The file's own stops (a handwritten or scanned file, `no_content`), the limits (`budget_job_*`, `conversion_oom`, `result_too_large`) and a removed account are not offered a retry: it would stop the same way. With no tries left the state is "Stopped", says how many times it was tried, and offers only "Upload it again as a new document" |
| Finished with `budget_daily`, or converted while the model was not answering | "Convert the missing items" | Only the items that were not converted are sent again |

`POST /jobs/{id}/retry` (owner only, CSRF, rate limits `retry` per address and `retry_user`
per person) puts the **same job** back in the queue: `queued`, `jobs.retries` plus one,
`jobs.attempts_at_retry` set to `attempts` and `jobs.given_back` to 0 (the limit of 3 interrupted attempts
and of 3 give-backs by a stopped worker count from there). What it does not do:

- **Charge pages again.** Pages are counted when a file is uploaded (`quota_days`); this is
  not an upload, and nothing in the route touches the quota. The route restarts the
  deletion clock, as any activity does.
- **Pay for finished steps again.** While a job converts, each model step whose answer is
  worth keeping (`pipeline.run.reusable`: not `model_*`, `budget_*`, `internal_error` or
  `crop_error` failures, which a new try could change) is stored in `step_records` under a
  key made from the element, its picture, its nearby text, the conversion options its step
  reads (equations: the course notation; tables: the tables switch; figures: exam mode and
  long descriptions, `pipeline.run._STEP_OPTIONS`), every
  behavior setting of the production profile and a digest of the conversion code and its
  prompts (`pipeline.run.step_key`, `code_identity`). A later conversion of the same job
  takes those answers instead of calling the model, so a retry spends only on what was
  missing; the cost and calls of the steps given back are taken off the new result's totals
  (`DbStepCache.reused_usd`), so `jobs.cost_usd` counts every step once. A changed key (a
  new course notation (equations), exam mode (figures), another model, a changed setting, a deploy that changed
  the conversion code) asks again: a stored fix is the model's answer after the code has
  judged it, so it is good for that code only, and nobody has to remember a version bump.
  The passes that ask about a whole page (a page read from
  its picture) have no element to store a fix under. Each of their answers is stored as the
  model gave it, under the key of its question (`models.question.question_key`, the key of
  the answers file), and a retry gets it back for the same question and reads it with
  whatever code it runs; only answers stored before the retry began are given back. When a
  job finishes with nothing a retry could improve, its element steps are deleted at once; its
  page answers stay for "Convert it again" and for another upload with the same page ("Revised versions"; from
  2027-01-04 on) and go with the document (`ops.retention.delete_jobs`:
  its owner deletes it, its keeping time ends, or the account is erased).
- **Lose decisions.** A partly converted result keeps what the person decided: the new
  result inherits the job's own earlier decisions item by item (`web/carry.py`, the same
  rules as for a revised upload), no `ReviewEdit` is added (they already are the job's) and
  the HTML is made again.
- **Skip a limit.** A retried job waits for the daily budget like any queued job; the job's
  own spend caps cover all tries together (`jobs.cost_usd` is kept); a person with 10
  documents waiting or converting is refused (429); a job has at most 3 tries (409, "No more
  tries": upload the file again as a new document); a job that is not stopped is a 409.

**Is the AI service answering?** The converter reports how every model request ended
(`convert_pdf(call_observer=)`); `web/provider_health.py` keeps the last few minutes in
memory. When the most recent 5 requests, all within 10 minutes, ended in `api_error` or
`timeout`, the public `/status` page says "Not answering since ...", and a document that is
waiting or converting says so on its page and in its status box; one answered request ends
it. A request refused for the key or the account (no credit) counts at once. Requests wait for a
service that is out (below), so it also counts once they have waited 90 seconds with no
answer to any; after 15 seconds a document being converted says that the service is slow.
While the service does not answer the worker claims no new document (log `claims_paused reason=model_service`): each would only end
unread. It asks the model one tiny question a minute, with nothing from any document, also while a
document's own requests wait for it (then the model those ask), and the first answer lets the waiting documents start. So one request that alone is always refused holds its
document and the queue for a few minutes, not for 10. `/healthz/ops` answers 503 meanwhile
(`model_service` on the admin page). It is this server's own memory, forgotten on restart.

**An outage costs time, not pages.** A 5xx, an overload or a connection that could not
be made, refused or not there after 10 s (`models.base.SendReply.failing`, `CONNECT_LIMIT_S`), pauses every request of the process, as a 429 does, and
is sent again after 1, 2, 4, 8, 15 and 30 seconds (`next_send`). The requests in flight share that
minute. After it a request goes on asking every 30 seconds, for 10 minutes (`LONG_OUTAGE_S`), when
it failed in a way that no request causes (`SendReply.never_the_request`: an overload, a 502 or 503,
no connection, or a 429 with a `retry-after`) and no request sent after that was answered
(`RateGate.is_out`). When one was, the service is coming back, often not for everybody at once: the
minute begins again, once, if the job has the time (`RateGate.refused`). A 500 or 504, which a page can cause itself, is given up after the minute, and so
is a 429 without a `retry-after`, as the account's monthly spending cap gives. Nothing is billed for those sends, they do not count as calls of the job (`JobBudget.settle`), and no money is held during a wait.
What bounds them is the job's time and the number of its requests: one is sent at most 31 times.

The waits end before the job's time does (`worker.AFTER_OUTAGE_S`: 3 minutes and 10 s a page before
the limit), and a call is cut off early enough to finish the file and store it (`worker.STORE_S`), so
a one-page document waits up to 13 minutes in all, and what was read is kept. A stop of the
server ends a wait at once, a cancel or "Delete now" within seconds (`worker.OUTAGE_BEAT_S`). The convert command waits the same way,
says so on the terminal, and Ctrl+C ends it. "Ask the model to read it again" waits a minute only.

**The conversion runs in a child process.** MuPDF reads the untrusted PDF on every page (layout
analysis, page types, the table detector, the text pass, tagged structure, source facts, every
crop), so the whole `convert_pdf` runs in a child (`web/isolated_convert.py` starts
`python -m readablestem.web.conversion_child`) that the worker can kill. `default_converter()`
is `convert_isolated`, which has `convert_pdf`'s signature.

- *The boundary.* Not "only the MuPDF calls": those are interleaved with the model steps (a
  crop is cut, its step is submitted, the next crop is cut) and pass page objects, which cannot
  cross a process. The child has no key, no database URL and no token (`core/childenv.py`,
  plus `TABLE_MODEL_DIR`) and asks the parent, over a socket, for everything outside: model
  requests (`VisionClient.run`), progress and stage progress, the step
  cache, the call observer. The parent answers with the job's real client, so spend
  accounting is unchanged: every reservation is still one conditional UPDATE on the job's row
  in the parent, against the job caps and the daily cap, and every database write is the
  parent's. Child to parent messages are JSON plus raw bytes, validated (a model request
  is bounded in images, tokens and size; its schema must be a pydantic model of this package);
  the parent never unpickles what the child sends. A model request is sent only for a model the deployment is configured with (every `*_model` setting and the fallbacks) and a schema one of the steps defines; progress must satisfy 0 <= done <= total <= `MAX_PAGES_PER_JOB`; at most `max(4, 2 x concurrency)` requests are open at once. At most 128 MB of the child's output waits to be handled at once (later frames wait on the socket), read in place without a second copy; model requests not yet answered count toward that, their images and their JSON, and the parent keeps only the checked request, not the message it came in. A request of over 1 MB of JSON (`MAX_REQUEST_JSON_BYTES`; the largest measured is 22 KB) is answered with an error and not sent. The result's crops come first, in frames of about 8 MB, and the parent keeps them to the end: with what waits, at most 400 MB (`MAX_KEPT_BYTES`; the reason is in docs/deploy-railway.md, "Memory, CPU and request size"). An answer over that, one frame over 128 MB, or over 64 MB of JSON in one (`MAX_JSON_BYTES`: once read, hostile JSON takes about 27 times its size), is refused before it is read, and the job fails `result_too_large` (`conversion_child_frame_refused`). A crop sent twice or with a name over 64 characters, or a last frame that counts other crops than came, is not the protocol: `conversion_crashed`. So is a child that does not read an answer for 60 s (`REPLY_LIMIT_S`): the loop that ends a child also answers it, and must not wait for ever. The result comes back as JSON
  (`DocumentResult`) and PNG crops, and is the same as an in-process run's apart from the
  timings (`tests/test_web_isolated_convert.py`). A model call still running when the child is
  killed finishes and settles in the parent; its spend counts, as an abandoned thread's did.
- *Limits.* Address space `CONVERSION_MEMORY_MB` (default 3072; measured peak of a conversion is
  1.6-1.8 GB of address space, 330-460 MB resident, on 4 documents of 2, 7, 7 and 11 pages; and, sampled
  from `/proc` on 2026-11-03, 0.77 GB of address space and 494 MB resident on 100 pages
  of the repository's fixtures (3.5 MB), 1.1 GB and 745 MB on 100 pages carrying 51 MB of
  pictures, both inside the default; all with
  `glibc` arenas capped at 2 (`MALLOC_ARENA_MAX`; without it the same runs peaked at 4.7-6 GB of
  address space); below about 1.5 GB the ONNX runtime of the table
  detector hangs instead of failing, which ends as `timeout`), plus twice the PDF; CPU time
  4 times the job's wall-clock limit (a backstop; the table model's thread pools are capped at 4 threads, `conversion_child.MAX_THREADS`, whatever the host's core count, so address space does not grow with cores and 4 busy threads cannot reach the CPU limit before the wall clock); `oom_score_adj` 1000, so the kernel prefers the child to the web process; no core file (it would hold the PDF); the
  child dies with the web process (`PR_SET_PDEATHSIG` on Linux, and the end of its socket).
  Its own process group is killed with it, which takes the render probes (`layout._probe_pages`)
  too.
- *Python's collector.* The child raises its thresholds as the web process does, and freezes what
  the imports made: 1.5 s of collector time on a 100-page file, not 8.7, at the same peak memory.
- *Wall clock.* The worker's own limit (`job_time_limit_s`) is unchanged. At its end the worker
  cancels the attempt, the converter sees that within 0.2 s, kills the child and the job fails
  `timeout`: no thread is left behind, so `conversion_abandoned` no longer happens for a hung
  MuPDF. Deleting the job, losing the lease and shutdown cancel the same way.
- *Outcomes.* A crash, signal or exit without an answer fails the job at once as
  `conversion_crashed`, running out of memory as `conversion_oom`, an answer over its limit as
  `result_too_large`, CPU or wall clock as
  `timeout` (a kill from outside is run once more, then `conversion_interrupted`, offered "Try
  again"). None of the four is retried: the same PDF would do the same again, so one poison file costs
  one conversion attempt and not three lease expiries (and not three crashes of the whole
  site). "Try again" is not offered for the first three; `MAX_RETRIES_PER_JOB` still bounds any
  manual try. Errors the pipeline raises (`LayoutError`, budget, configuration) come out as the
  same errors and the same codes as before.
- *Shutdown.* SIGTERM stops the worker: the attempt is cancelled, the converter kills the child
  at its next poll (at most 0.2 s) and the lease ends now, so another instance requeues the
  job as before. The child holds no files and no connections, so killing it needs no clean-up.
  This begins at the signal and does not wait for the requests under way (`GRACEFUL_SHUTDOWN_S`).
  The model requests already sent are paid for, so the process then waits for them, at most until 25 s after
  the signal (`ANSWERS_WAIT_S`): each hold on the job's row is replaced by what the request cost, and an answer about a whole
  page is kept for the job (`DbStepCache.keep_late`) unless the job was deleted or has ended
  meanwhile. The next attempt looks in the database once more before it asks a question, so it finds what
  came after it began; a page it reaches before the answer has come is asked for again, and both requests are counted. A request not answered by then keeps its whole hold on the row and is asked again.
  Ctrl+C does not wait for them; `serve --reload` ends the server with a SIGTERM, so a file saved during a conversion does.
- *Cost.* A fresh process per job, so its start and imports are paid by every job (a fresh
  process also means one document is never in memory another was in). Measured on the
  development box (16 cores, other work running; fake models; a warm web process for the
  in-process figure): the 2-page `lecture_notes.pdf`, median of 7 runs, 0.43 s in process and
  2.46 s in the child (+2.0 s; with tables rebuilt 0.36 s and 2.49 s); a 7-page paper, median of
  3 runs, 12.3 s and 13.6 s (+1.4 s; with tables 12.8 s and 14.5 s, +1.7 s). The overhead is
  about 1.4-2 s a job here, from starting Python and importing the pipeline; the
  child also loads the table models, which `PRELOAD_TABLE_MODELS` no
  longer does in the web process (the models would only sit in memory there). On one vCPU the
  imports and the model load take longer (deploy.md, "Sizing": 4-5 s for the models alone).
- *The finished file.* The file the conversion writes knows no job: not its version line, its
  file name (the title of last resort), a part's page numbers in the longer file, or the decisions
  carried from an earlier version. So before the document is called done, a second child
  (`python -m readablestem.web.finished_page`) makes the file again from the checked result and the
  crops, as the first view would (`Worker._page_ahead`). It is confined like the first and never
  sees the PDF; it gets its input as a pickle on standard input, from the parent, and answers with
  JSON and the page, which the parent does not unpickle. The parent reads at most twice the crops and
  64 MB of that (`sandbox.run_confined`, `max_output`), and 16 MB of JSON. `Worker._write_result` stores that page as
  current only if everything it was made from (`finished_page.PageInputs`: the result, the crops,
  the title, the contact line, the file name, the version, the day of the last decision) is what the
  row holds in the transaction that stores it. A title set in between means it is stored
  marked out of date, and the first view makes the file again with the pictures it holds. A child
  that failed, wrote too much, or took over `finished_page.LIMIT_S` (240 s), means the conversion's own file is
  stored, marked out of date. A short document's page the worker makes itself, as a first view would, because
  starting the child takes longer. Nothing stops it there, so `finished_page.quick` estimates the time first,
  from the pixels of the pictures and from the length of the result's JSON times the longest text in it (the
  time of a formula grows with the square of its length), and allows 1.2 s. The slowest documents found that it
  accepts take about that; of eight real short ones seven are accepted and take under 0.4 s (2026-12-27). The cost is one more start of Python (about 1 s) and the render,
  nearly all of it encoding the pictures (100 pages with 85 kept as pictures: about 25 s on a quiet
  machine, 40 s on a busy one). The conversion does not encode them as well: the worker asks it for
  a page that only names each picture by the SHA-256 of its crop (`pictures_by_name`,
  `figure_images.by_name`), as only the checks of its words read that page. Stored in place of
  the finished file it stays that small; only if the first view cannot make the page either is it
  shown, with the crops themselves put in (`figure_images.filled`, in `routes/jobs.py` `_remade`).
- *What the web process takes from the other children that read an upload.* At most 256 MB of a part cut out of
  a PDF or a drawn page (`sandbox.MAX_CONFINED_OUTPUT`; a server whose `MAX_LARGE_UPLOAD_MB` is set above that needs it raised
  too), 4 MB of an answer in JSON (`sandbox.MAX_JSON_OUTPUT`), and of the upload check the size of the file it
  was allowed and two lines of 4 KB. A child that writes more is ended, and the step fails as for one that crashed.
- *Still in the web process.* Not conversions: the sample document's crops when the
  image has none (`web/sample.py`, once per process, from a file shipped in the repository) and what the review screen cuts
  through `web/page_images.py`, which already uses the probe's child.

`Worker.run_once()` processes one job synchronously, for tests and scripts.

## The job page

Code: `web/routes/jobs.py` (routes), `web/job_page.py` (every rule and sentence), `web/views.py`
(what is read from the database), `web/outcome.py` (stops and outages), `pipeline/source_facts.py`
and `pipeline/notices.py` (what the pipeline measures and derives). `job.html` holds the heading and
the status, and `_job_waiting.html` or `_job_body.html` the rest; the look is in DESIGN.md. Tests:
`tests/test_job_page_rules.py`, `tests/test_web_job_page*.py`, `tests/test_job_source_facts.py`,
`tests/test_job_notices.py`, `tests/test_job_progress.py`.

**The state is said once**, in `#job-status-region`, a polite live region: the label, one line, and
the one main action (`#next-step`: the review while decisions are open; when
`State.download_in_status`, comparing with the PDF until the document is marked as read against it, then the
download, with the other beside it; "Job states" above). Nothing else on the page says the state again.
`/jobs/{id}/status` is polled every 3 s while the job waits or converts and answers 204 when nothing
changed. The answer that says it finished (`data-finished`) also sends the heading and `#job-body`
out of band, and focus moves to the region only when it was in what went. The box changes for each
step, not for each element, so a screen reader hears each step once.

**While it waits or converts.**

- The steps (`_job_progress.html`, `#job-progress`) are polled apart from the status, outside the live
  region. Each count moves on its own events: the layout's pages (`layout.analyze(on_page=...)`), the
  pages read from their pictures (`image_page.run(on_page=...)`), then equations, figures and tables. The last
  one, `finish`, is the worker's own: the finished file, made once the reading is done.
- A waiting document says its place in line (`job_page.queue_sentence`). There is no percentage, no
  estimate and no finish time.
- How long it has been stands outside the live region (`_wait_note.html`, `JobView.waiting_since`; a
  waiting job that was tried again says nothing, since its upload is not when it began). Past ten
  minutes or twice its own estimate, whichever is more (`job_page.slow_after`), a note in its own
  polite region says it is slow and that nothing is lost.
- When a poll fails, or one is given up after 40 s or more, `_poll_failed.html` says so. A poll that changes
  nothing (204) is silent.
- Without JavaScript the page links to itself, and `?auto=1` reloads it every 15 s, only when chosen.
- `#notify-box` offers a browser notification. Nothing is asked until its button is pressed, and it is
  sent only when the page is not in front.
- Cancel keeps the upload. A waiting document stops at once and its pages are given back; a
  converting one stops at its next step.

**When it is finished** the page is, in order:

1. What to do: with decisions open, one link for each kind to its first decision and a draft download
   that says on its own page what students would get (`job_draft.html`, `job_page.draft_sentence`);
   with none, `_job_ready.html` (`#ready`), what to look at before posting and how to post. In the
   last hours before deletion (`retention.SOON`, under 6 hours) the owner gets the storage block here
   first (`retention_soon`); otherwise it is in `#settings`. Nobody else is told, because nobody else
   can keep the file longer.
2. The student page in small, with links that open it and read it aloud. The frame
   (`/jobs/{id}/preview?v={result_version}`) is `aria-hidden`, `inert` and sandboxed: a picture for
   people who see the screen. Loading it is not a visit: it counts no view, doesn't mark the document
   as looked at and restarts no deletion clock.
3. What was not handled, and what carried over from an earlier version ("Revised versions" below).
4. Folds, closed unless they ask something: `#worth-checking`, `#formats` (`_job_formats.html`: Canvas,
   Common Cartridge, Word when pandoc is installed, EPUB; not while decisions are open), `#results`
   (open with gaps or when a new conversion is offered), `#changed`, `#for-students` (open when the
   state asks for it or a field has an error), `#settings`, `#record`. A link into a closed fold opens
   it (`openAround()` in `app.js`).
5. Delete, last, which asks on its own page.

People the document is shared with see only what is theirs. A stopped document has its reason in the
status region, once, then what can be done (`#stopped-actions`: the state's own steps) and the error
code for a report. A scanned or handwritten PDF's message depends on whether reading such pages is
offered (`outcome.scans_message`).

**Every line is made in one place.** `core/page_checks.py` is the table of the lines a job can show
(code, page or document, tier, what measures it, where it is listed, what it asks a person to look at,
whether the record lists it as not checked). `page_checks.make` is the only way a `Notice` is made: it
takes the tier from the table and refuses a code that isn't in it, so a measured fact can't be left
without a line. The sentences are in `messages.py`. Rows marked `not_checked` are also listed by the
review record (`record.notice_not_checked`).

**Notices** (`job_page.notice_lists`, from `pipeline.notices.current(result)`: derived again from the
fixes as they are now, plus the stored ones of other codes).

- "Not handled" holds only what was found and not converted. What was converted is counted under the
  handled lines, and what the file does not contain is not listed.
- A notice never adds a decision: a table kept as a picture is counted once, as its fix, and pages
  kept as pictures for one reason once, as their group.
- A paragraph or list item flagged `rtl_text` or `option_labels`, and an element whose words the
  finished page lacks, has a decision of its own (`notices.text_decisions`,
  `notices.not_on_page_decisions`). Its notice is derived from that decision while it waits and is gone
  once it is made. A result stored before has the bare notice, which holds the job
  (`page_checks`, `holds`). Such a decision carries over to a revised upload (`carry.CARRIED_KINDS`).

**A file that looks cut off** (`source_facts.repair_notices`, `_job_cut_off.html`). A PDF MuPDF had to
repair whose last pages are empty gets one required notice, `file_cut_off`. The owner uploads a fresh
copy or goes on with the pages there are (`POST /jobs/{id}/cut-off`, finished jobs only:
`notices.continue_cut_off` sets the notice's review to "none"). The notice stays after the answer, so
the summary never says everything was converted, and the student note, EPUB, Word file, Canvas README,
record and Listen say which pages are not in the file (`checked.cut_off_of`). A repaired file with
content on every page, or empty pages only in the middle, gets the optional `file_repaired`.

**Compared with your PDF** (`_job_card.html`, `job_page.before_after`; results with `source_facts`
only). Up to 7 rows chosen from what the PDF has: what a screen-reader user can do in the PDF and on
the student page. For a tagged PDF it says "perhaps, we did not check", and there is no score. It then
shows up to four equations, picked by the structure their text layer loses, with both readings
(`job_page.pdf_reading`). That text is document content: never logged.

**Results.** Decisions are the one unit, counted as on the review screen and in My documents. A
heading made bold text is a decision, never "shown as a picture" (`pipeline/checked.py`). There is no
model cost, internal code or confidence here; the owner sees what the conversion cost on the review
record page. What did not run on the file is listed beside what did (`checked_words.checks_ran`,
`DID_NOT_RUN`).

**For students** (`web/routes/job_settings.py`, `web/titles.py`). Every form here is owner only,
CSRF-checked and for finished jobs; an unusable line shows the job page again (400) with the error
under the field and the typed text kept. None of it is logged.

- *Title.* The field starts with `jobs.title_override`, else what the file's `<title>` already is
  (`assemble.document_title`; docs/output.md "One title"). Another title is stored and the HTML made
  again (`assemble.render_html(title_set=True)`); it then names the document on every page and in the
  download's file name. Empty, or the suggestion, clears the choice.
- *Contact line.* An email or an http(s) address (`titles.clean_contact`). It goes into the student
  note and each note about something not converted (`assemble.contact_link`, which checks it again). A
  `mailto:` subject names the item by kind and page, never its content. The draft has no such link,
  because the person who checks it is not the student (`assemble.DRAFT_CONTACT_NOTE`). The app sends
  nothing.
- *Language.* The line says where the language came from. An assumed or mixed one is a required
  check, which the job's state lists until the control is used. Only a language in
  `pipeline.language.LANGUAGE_NAMES`, or the document's own, is taken. The choice goes through the text
  pass's rule (`text_pass.set_document_language`): `lang_source="user"`, the language notices dropped
  and the passage languages worked out again. Then the HTML is made again (`review.rerender_html`)
  and `jobs.result_version` bumped.

## Review screen

| Code | What it does |
|---|---|
| `web/routes/split.py` | the review screen, page images, marks |
| `web/queue.py` | the decisions, numbered, in order |
| `web/compare.py`, `web/speech_diff.py` | what differs in an equation, crop geometry, where two readings differ |
| `web/page_images.py`, `web/pdf_probe.py` | rendering in a child process |
| `web/probe_child.py` | the child itself: started for a question, or the one that waits for it |
| `web/ahead.py` | the next question's pictures, drawn while this one is read |
| `web/drafts.py` | the last draft of each document, or the finished file whose pages are turned, kept in memory for the next request |
| `web/view_pictures.py` | the student page cut into its words and its large pictures, for `/view` |
| `web/routes/review.py`, `web/review.py` | the decision POST, Undo, the list view; the rules (order, eligibility, validation, table edits, the review version) |
| `web/edit_check.py` | an edit checked like a proposal |
| `web/table_card.py`, `templates/_table_card.html` | the table card |
| `web/page_edits.py`, `web/routes/edits.py`, `templates/_page_tools.html` | the page tools |
| `web/return_to.py` | back to the decision after signing in again |
| `web/messages.py`, `web/notice_places.py` | what each code means, and where a notice belongs |

The markup both views share (hidden fields, an equation's readings, a figure's fields, the
other choices) is in `templates/_review_shared.html`. The tests are `tests/test_web_review*.py`
and `tests/test_web_edit*.py`, with `test_web_page_images.py`, `test_web_marks.py`,
`test_web_compare_queue.py` and `test_web_notice_places.py`; the ones ending in `_browser` have
the `browser` marker and the ones ending in `_postgres` the `postgres` marker.

Most documents need only a few decisions, so the screen asks them one at a time beside the page
they are on. The look is in DESIGN.md.

### The review screen (`/jobs/{id}/review`)

**Order of the page.** In the document the decision comes first (`#decision`): the question, its
evidence, the answers and two lines of links. Then comes the page of the PDF (`#page-view`). On a wide
screen the grid puts the page beside the decision. Stacked, links lead from the decision to its place
on the page and back. The optional items, the answers given, the page changes and the keyboard shortcuts are in
the list view, one link away. The notes on a page are on the page's own view (`mode=page`): the page
reader's before the page's tools (`#about-page-title`), the small ones after the page
(`.page-notes-area`, outside the sticky pane so it can't push the picture out of the window). A
question whose page has any links to them ("Notes on page 4"). Up to 12 decisions
(`MAX_STEPS`) are shown as numbered steps, more as a progress bar, and a single one as neither.
A heading group, a page group and a same-place group each count as one decision, here and in
every other count.

**One question for each decision.** `#decision-title` is the question. The evidence follows it,
then the answers as rows (`.answers`), in the flow of the page, and the rest in a fold (`other_ways` in
`_review_shared.html`; not folded when they are all there is). Each answer says what students get. An
answer has the filled button only when the PDF's own text gives it (one letter's style,
`compare.suggest_fix`); where the tool's own output is all there is to judge, the answers have equal
weight. The confidence, every failed check with its code, and the report link are on the item's card in
the list view. By kind:

- *Equation.* The crop from the PDF and the proposal at the same scale. The crop is a little wider
  than the equation (`compare.context_clip`), so a letter's weight can be judged against the body
  text; the render child paints over the words its edges would cut (`--trim`). The proposal's
  MathML gets its size and left edge in `cqw` from the marks' rules, and is set in Latin Modern Math
  (`static/vendor/fonts`), because in a browser's default math font a plain omega is as heavy as a
  bold Computer Modern one. The differing symbol is outlined in both: by the child in the crop
  (`--mark`), by `class="flagged"` in the MathML. "What differs" says the same in text, from the
  equation step's own rules (imported, not copied), five rows and the rest folded. Nothing of this
  is stored. A style the text layer can't carry (a double-struck R from an MSBM font is a plain R
  there) is never called a difference: the screen asks the reviewer to look at the picture.
  "Compare in words" gives both readings aloud, with the words that differ in `<mark>`; only
  symbols are compared, not the words that carry structure, which a flat text layer can't have.
  When the proposal changes the meaning, the first answer is the repair (`compare.suggest_fix`,
  offered only when it passes the checks and leaves no meaning-level difference), and accepting is
  the second one.
- *Symbols the tool was unsure of* (`Element.alternatives`, `web/reading_chips.py`): one button for
  each other reading of a symbol, at most three symbols of three options (`MAX_DOUBTS_PER_READING`,
  `MAX_OPTIONS_PER_DOUBT`), each with how the whole
  equation would then be read aloud. *Two readings* (`EquationFix.other_latex`,
  `other_reading_for`): the page's reading and the close-up's as two versions to choose from, with
  the same buttons when they differ in a few symbols only. Each button is a small form that posts
  an ordinary edit with the whole LaTeX, so it works without JavaScript and goes through the same
  checks, record and Undo. Nothing is selected beforehand. They show only while the decision is
  open and only for the LaTeX they were made for. The record says a reading was chosen
  (`ReviewEdit.after["second_reader_choice"]` or `["page_witness_choice"]`, names kept for stored
  rows) only when the form says so and the LaTeX is one the card offered (`review.offered_latex`).
- *Figure.* The crop, its caption, and the description. A figure can be answered as it is, with
  the reviewer's words, or without a description, which takes the description from students who
  use a screen reader and so needs a checked box (`data-needs-tick`; the server refuses it without
  `acknowledge`, `FIGURE_KEEP_ACK`). `action=save` keeps the words and leaves the decision open.
  The help is for the kind of figure (`routes/review.ALT_GUIDANCE`). A chart's data table can be
  removed, not edited. The long description is at most `figure_details.LONG_REVIEW_MAX_CHARS`; its
  field shows when there is one or a table, or when one was asked for and not made
  (`long_description_missing`, `picture_writing_not_transcribed`). A form without these fields (the
  list view) keeps both; marking a figure decorative drops both.
- *Heading group.* One card for every place the same heading stands, with the first in its band of
  the page (`compare.band_clip`, snapped to whole lines by `pdf_probe.snap_band`). What the page
  itself suggests comes first (`hg.suggest`). The level choice opens by itself when the
  proposed level would skip one. Deciding them one by one sends `stay=<group key>`, so the reviewer
  returns to the group while any of it waits. Once decided, `scope=all` changes every heading of
  the group again and leaves alone the ones already that way.
- *Table*: "The table card" below.
- *Places with the same doubt and the same answer* (`core.triage.join_places`, a shared `sg-` group
  key): one card that shows every place. Accepting it accepts only places the card shows. Each
  can be opened alone, and the others keep waiting.
- *Pages kept as pictures* (handwritten, scanned, or nothing readable; docs/layout.md "Hidden text
  and page types"): one card for every page of one reason (`page_group_view`, a `pg-` key). It says
  which pages, what students get, and, for a page that was tried, that it could not be read this
  time and why. That reason comes from the pass's record (`outcome.tried_pages`,
  `ImagePageRecord.outcome`, a code for each page and never text), because the fix keeps the
  reason of a page never sent. The owner can have the pages read again where another try may end
  differently (`outcome.READ_AGAIN_OUTCOMES`) and a try is left: it is the job's own retry,
  `/jobs/<id>/retry`. A whole page can also be left out of the student page (`_leave_out.html`, the
  page tools' route with `after=review`), with the decisions that wait on it.
  "Hidden text in the PDF" gives a count, never the text.

**`reject` is named for what it does** (`reject_words` in `routes/review.py`): for each kind, what
students get instead. The action posted is still `reject`, so stored results and ops counts don't
depend on the words.

**After an answer** the form redirects (303) to the next open decision after this one
(`queue.next_open`, wrapping round), or to the done panel, which says how the document stands
from the job's own state (`SplitBuilder.ready`, `ReadyView`) and leads to the downloads. A job
that stopped early shows its outcome instead, with no download. The next question takes focus
(`autofocus` on a `tabindex="-1"` heading, so it works without JavaScript; there is no URL
fragment, which would cancel it) and is described by `#decision-notice`, the status line that
says what the last answer did. A refused edit comes back on the same decision (422) with the error
summary and the field open.

**Tier, sources and the risk order (`core.triage`).** `tier_for(fix)` is the one place a tier is
decided (required, optional or none): a fix is required when the pipeline asked for a decision
(`Fix.review`, which a review never changes) or is waiting for a person whatever its stored tier
says, as in a result stored before tiers existed. Every counter and the queue call it. `SOURCES`
is the one table of what can raise a required decision: `pipeline` (the conversion's own steps),
`text` (layout doubts: `text.rtl_order`, `text.option_labels`, `text.lines_missing`), `source_read`
(a LaTeX or Word source) and `decoration` (a figure called decorative that nothing proves is). A
source with no row can raise nothing, and a name outside the table is refused when the fix is
built. A fix keeps the list of sources that raised it (`Fix.sources`, empty meaning `pipeline`); a
second source adds its name (`add_source`) and makes no second decision.

`risk_rank(fix)` puts a required decision in one of five bands, fixed when it is asked
(`Fix.band`, set by `stamp`: a review changes the checks the band is read from, and the numbers of
the decisions must not move):

1. nothing usable was made for content a student can't get another way;
2. what a student reads is or may be wrong (a failed check, a text doubt, an unproven decoration);
3. order or structure of a page (no source raises it yet);
4. confidence under the bar with no failed check;
5. repeated headings and other weak structure.

The queue walks the bands in this order and, inside a band, in page and reading order; the list
view keeps its sections by kind and orders each the same way. Once every decision of bands 1 to 3
is made and some of 4 and 5 are left, both views say how many lower-risk ones are left and that
the document is a draft until all are made (`triage.stopping_line`, `queue.stopping_words`). They
never say it can be shared: a band 4 reading can be wrong. `review_load` counts required decisions
by band, source and class.

**Undo.** The notice after an answer has Undo. It puts back every fix the job's last review write
changed, from the `before` snapshot of its `ReviewEdit` (`web.review.undo_last`), and is a write of
its own, recorded as `undo`. It undoes only what was just done: the form carries the version that
write made, so a write made since refuses it, and an undo is never offered for an undo. Edits
stored before snapshots held the checks can't be undone, and Undo isn't offered for them. With
JavaScript the words that had been typed come back as well ("Drafts" below).

**Your answers**, in the list view, lists what the reviewer decided, apart from the optional items and
from what was accepted automatically. Each line says what the item is (a heading's words, the start of
a description, the equation itself), not only its number.

**Edits are checked like proposals** (`web/edit_check.py`): the same cleaning, LaTeX validators,
conversion, MathML checks, spoken version and cross-checks against the PDF's own text
(docs/steps.md), with the step's check names and codes, and with the course's notation in force
(`web.notation.in_force`). What fails is one of three kinds:

- *It can't be used* (LaTeX that does not convert): never saved.
- *It differs from the PDF where that changes the meaning* (`symbol_mismatch`,
  `text_layer_mismatch`, `style_mismatch`, `course_notation_mismatch`, `glyph_style_mismatch`,
  `sign_mismatch`, `number_mismatch`, `case_mismatch`, `species_mismatch`, `accent_mismatch`): not
  used until the reviewer presses "Use my edit anyway", because the PDF's text is sometimes wrong.
  That saves the edit with its failed checks, and the `ReviewEdit` records `"anyway": true`. Some
  of these are only notes on a proposal; a typed edit is held to all of them, because it has no
  second reading to settle it and a person is there to answer.
- *Small notes* (a cosmetic style, no spoken version): saved, and listed.

Saving what the item already has is refused, so it is never counted as a correction. With
JavaScript, htmx posts the LaTeX to `/jobs/{id}/review/{element_id}/check` 0.6 s after typing stops
and shows the same findings from the same function (`_edit_check.html`). One short sentence goes
into the field's live region, not the whole list. The route stores nothing and, signed out, answers
204 and leaves the page alone.

**Accept never drops an edit.** Accept and save share a form. Accept with a changed field is
refused on that field, with the change kept. Fields the form did not send are not compared. With
JavaScript the bar offers only the answer that fits what is in the fields.

**Stale tabs.** Every review write counts itself on the job, inside its transaction after the row
is locked (`web.review.bump_result_version`, `jobs.result_version`), and every review form carries
the number its page was drawn at (`version`). What refuses a form depends on what it acts on
(`routes.review.refuse_stale`):

- A write on one item, on a group's members or on the items of a many-item action is refused only
  when a write since then changed one of those items (read from the `ReviewEdit` rows, which record
  the number each write made). Two tabs, or two cards answered one after the other from one page,
  both save.
- A write that depends on the whole document is refused when anything changed: Undo, a page left
  out or put back, a region added, "Not an equation", a paragraph split.
- A write since that left no row (the tool's own, a setting) refuses both.

A refused form gets a 409 and nothing is applied: the decision is shown as it is now, the notice
takes focus, what was typed stays in the field, and the reload link is a GET. A form that sends no
version is not refused: the guard is for tabs, not a lock.

**When the session ends** (`web/return_to.py`).

- A page asked for while signed out is remembered, and signing in goes back to it
  (`auth.finish_login`). The pages are the GET routes whose function takes the signed-in or the
  admin user, collected from the routers when the app is made (`return_to.build_pages`), so a new
  page needs no list. Only such an address, with a plain path and a query of ids and numbers, is
  remembered, so it is not an open redirect. A request for a picture, a stylesheet or a poll
  (`Sec-Fetch-Dest` other than `document`) is not remembered. The address lives in the signed
  session cookie, which signing in clears.
- A page that polls and meets an ended session is sent whole to the sign-in page (401 with
  `HX-Redirect`, `return_to.signed_out_htmx`), and htmx's `HX-Current-URL` is what is remembered.
- A form posted while signed out answers with the sign-in page, says it was not saved, and signing
  in lands on that decision, also when the cookie itself expired. A form whose token is from before
  the reviewer signed in again says it has expired and links back to the decision. The server never
  sends typed text back on these pages.

**Drafts.** With JavaScript, what is typed into a decision's fields is kept in this tab's
`sessionStorage` under `readablestem.draft:<form address>` (with `#<data-draft-key>` where two
forms post to one address) and put back when that decision is shown again, with a line that says
so. When the answer is saved (`data-saved`, `data-saved-also` on the notice) the drafts of that
address go, and what was typed for the last save is set aside under
`readablestem.draft:last:<form address>`; Undo (`data-undone`) brings it back. Cancel
(`data-forget-draft`) and signing out in that tab forget them, and nothing leaves the browser. When
storage is full the page says so and drops the older draft, so nothing claims protection that is
not there.

**The page and its marks.** Page numbers are links, with a count where a decision is open; an open
group counts on the page of its first item still waiting, so the pages add up to the total. Every
fix on the page is a link on the picture, in one of these states:

| Mark | Shape |
|---|---|
| A decision still open | solid frame and its number |
| A group's item on another page than the one it counts on | thinner frame, the number outlined |
| The selected one | thicker frame, `aria-current` |
| An optional item, or a notice about text | dashed frame; its "Note" label on hover, focus or selection |
| Accepted or decided | dotted frame, only with accepted items shown |

There is no legend and no second list of marks: each mark's name says its kind and state, and in the
sticky pane a list took the room of the picture and ran over the footer (WCAG 2.4.11).

A mark is two boxes (`web.marks`): an invisible link, at least 24 CSS px each way at the smallest
size the page is drawn (`.page-frame` is at least 36rem wide and scrolls in its own region) and 44
px where there is room, and inside it a frame that hugs the item. On a dense page overlapping links
are pushed apart, each by part of the overlap and never so far that a link stops covering the
middle of its own item. The layout covers every fix of the page, shown or not, so no subset
overlaps. The work is bounded (`marks.TRIES_PER_MARK`): elements that overlap each other can't be
separated and stop at the bound. Numbers stand beside the frame, or in the margin for an equation
in a line of text, and move along their line where they would cover each other, into the other
margin when the near one is full; those of one line stand in the order of its items, and the open
decisions get their places first (`marks._space_tags`). A frame has no fill, so the text under it
stays readable, and of several items on one spot only the first has its frame drawn at rest
(`marks.same_spot`). In forced-colors mode the marks keep their own colors, because the page
picture stays white whatever the theme.

**The marks' rules.** The positions stand in one `<style>` element in the head of the screen
(`PageMarks.css` in `routes/split.py`), a function of the boxes on the page, the page's size and
the equations' font sizes: numbers of ours and element ids. An id that is not a plain name
(`deps.ELEMENT_ID`) gets no rule, so nothing from a document can add one or end the element. The
policy of that one answer allows the element by the hash of its text (`security.csp_with_style`);
a text that differs in any way is refused by the browser. Every way of showing the screen, a refused
answer too, goes through the one response of `split.split_page`, which sets the policy. No htmx answer
brings a page's marks: a swap would keep the policy of the page it lands in, which does not know
them. The rules are not a stylesheet of their own because the first paint has to wait for them (a
mark without its rule would show at the top of the picture, and `app.js` reads a mark's place to
scroll to it), and a second request gets its answer after the pictures of the page.

**Page images.** Rendered when the browser asks, from the job's own upload, in the upload probe's
child process (`python -m readablestem.web.pdf_probe render ...`, 768 MB address space, 20 s), never
in the web process: a page that crashes MuPDF kills a child. Whole pages are at 144 dpi (long side
at most 2000 px), regions at most 1600 px. A render needs a slot (`page_images.render_slot`), taken
before the upload is loaded, so no waiting request holds a copy of the PDF: four for each person
(`MAX_RENDERS_PER_USER`; a fifth is refused at once, 429 with `Retry-After: 2`) and two children for
each instance (a request waits at most 3 s, then 503). The web process keeps at most 32 MB of the
pictures it just made in memory (`CACHE_BYTES`), each for at most an hour (`KEEP_S`), behind the access
check, and drops a job's when it is deleted (`forget_job`). Nothing is stored on disk or in the browser
(`private, no-store`), and a job past its retention time, deleted, or someone else's answers 404. A failed render answers 503 (logged as
`page_image_failed` with a code, no content). `app.js` asks once more after 1.5 s and then says the
picture could not be shown; the decision still works.

*The next question's pictures* (`web/ahead.py`) are drawn while the person looks at this one. Once a
review screen is sent, one thread draws the pictures of the question an answer or "Skip" leads to
(`split.next_pictures`) into the same memory cache, one at a time, with the picture routes' own check that
the document is this person's to review. A drawing takes no slot. It starts only while no request draws or
waits to, and then runs to its end (20 s at most, as any drawing) beside the requests that come meanwhile,
so three children can run at once. Only the last screen of each person counts, and a drawing starts within
30 s of it or not at all. While more than three people have opened a review screen in the last 30 s
(`ahead.MOST_PEOPLE`), nothing is drawn ahead. A picture asked for while it is being drawn waits for that
drawing, 3 s at most, and is then drawn by its own request. Where the guess is wrong (an answer that takes
the item out of the questions goes to the next note on the page) or nothing was drawn ahead, the picture is
drawn when it is asked for.

**The child that waits** (`web/probe_child.py`). Most of the time a small question to `pdf_probe` takes is
the start of its child: the launcher, the interpreter, loading MuPDF. So `readablestem serve` keeps one that
has done that (`pdf_probe wait`), confined like every other. The upload checks, the chapter list of a large
file, the cutting of parts and the pictures all ask through `probe_child.child`: the child that waits takes
the question, says it has it, gets the PDF, answers and ends, and then the next one is started. While none
waits (several people at once, the first moment after an answer) a child is started for the question. A
waiting child that does not say within 5 s that it has the question is replaced by a new one, which gets the
file for the first time; a file that ends a child is not tried on another. No other process has one: not the
command line, the hourly jobs or a conversion.

**Page sizes.** The marks need each page's size in points, stored with the result
(`DocumentResult.page_sizes`). A result stored without them gets them from the PDF once (`sizes` in
the same child) and only that key is added to `result_json`. If that fails, the page is shown
without marks and every item is still in the list view.

**The table card** (`web/table_card.py`, `templates/_table_card.html`).

- *What it shows.* The table in the PDF, then the proposal as students would get it, written by the
  output's own serializer (`pipeline.table_html.render_table`) in its own named, focusable box
  that scrolls sideways. Every cell has a rule round it, so a cell spanning the wrong rows shows.
- *What the checks found* (`TableCard.findings`): the failed checks as sentences, and any structural
  problem of the grid no check reported (`core.types.grid_problems`,
  `web.review.GRID_PROBLEM_SENTENCES`), each with the one correction that answers it
  (`FINDING_FIXES`). A failed check of the words or of a math cell also lists the cells that differ,
  by row and column, at most `DIFFERENCES_SHOWN` (8), then a count; the same cells are marked in the
  table (`cell-differs`: a dashed frame and a ≠ sign, so color carries nothing). The list is worked
  out when the card is drawn, by the table step's own comparison (`table_step.text_differences`,
  `maths_differences`), so a `Check` holds no cell text. When the two grids can't be compared cell
  by cell there is no list.
- *Change the table* (`#table-correct-<id>`, a fold after the findings): one cell (a GET that comes
  back with that cell's form open, `?item=<id>&cell=r3c1`), the headers, and the grid read from the
  PDF where layout built a sound one that differs (`Element.table`). The bar after it follows the
  headers form through `data-decide-form`, so a checked box and the bar never say different things.

Every change is one POST to the decision route (`change` is `cell`, `headers`, `use_local` or
`not_a_table`), stored with a `ReviewEdit`. It decides the table only when every required check of
the table as it now is passes (`web.review.table_still_open`); otherwise it is saved and the table
keeps waiting, so one cell put right can't settle a table whose headers are wrong. The reviewer
stays on the table, with one way on to the next decision when it is settled. The rules:

- *Headers.* A data table of two or more rows with no header cell is a choice (`headers_required`,
  `TableCard.needs_headers`): the first row, the first column, both, or not a table. Accept is
  refused for it on the server too. Checking a box makes the first row's cells column headers
  (`header_rows` 1) or the first column's body cells row headers (`header_cols` 1) and stores
  `header_source` "reviewer".
- *A cell.* Text is cleaned like a description, at most 1,000 characters. A math cell's LaTeX goes
  through an equation edit's checks (`web.edit_check.check_cell_edit`) against the PDF's text in
  that cell, with the same "Use my edit anyway". A cell that is also an equation of the document
  (`TableCell.equation_id`) is one reading: a change to one is made to the other. Text typed into an
  empty cell of the header row or column makes it a header.
- *Structure.* An edit that would give the grid a structural problem it did not have is refused with
  what it would break. A problem the proposal already had doesn't block a cell.
- *The grid read from the PDF* (`use_local`) replaces the proposal. Its words are the PDF's own, so
  the notice doesn't claim they passed a check. Math its text gives flat (a stacked fraction, a
  vector arrow: `assemble_tables.flattened_cells`) is the error `flattened_maths`: the table can't be
  accepted, and the document keeps the picture, until those cells are LaTeX.
- *A table the model judged not a table of data* (`written_as_text`) is shown as its text in reading
  order. A grid of numbers judged so is not written as text, because its values would lose their
  columns: the grid read from the PDF is proposed instead, as a decision (`numbers_not_a_table`).

After an edit the fix's checks are the ones the review ran (`web.review.table_checks`), so a finding
stays until it is put right; a failed one is a warning on the change, never a refusal. The `review`
event gets `change=...` and nothing of the table. The list view's card shows the crop, the proposal
and the answers, and sends header and cell changes to the review screen.

**Rough edges.** *Accept all clean tables* (`POST /jobs/{id}/tables/accept-clean`): with two or more
tables that wait although nothing was found wrong with them (`web.review.is_clean_table`), one
button accepts them in one write, one `ReviewEdit` each and one Undo. *Not a table*
(`change=not_a_table`): the table is written as text from the grid read from the PDF
(`table_step.text_grid`), else from the proposal's; refused for a grid with no text or with
flattened math; the grid read from the PDF makes it a table again. *Read this cell with the model*
(`POST /jobs/{id}/tables/{element}/read-cell`), for a math cell with a place on the page: what is
read goes through the cell's checks as if typed. Items read from a picture of a page
(`IMAGE_PAGE_REASON`) are never part of a many-item accept, whatever their checks say (ADR 0007,
point 12).

**Keyboard and focus.** "Skip to the question" leads to `#decision-title`. The shortcuts N (next), P
(previous), A (accept) and E (edit) act on the one card this screen shows; the list view has no such
card and no shortcuts.

- They are on until turned off (`#shortcuts-on`; `readablestem.review-shortcuts` in `localStorage`;
  WCAG 2.1.4). The switch and the list of keys are at the end of the list view (`#shortcuts`), and
  "Keyboard shortcuts" in a question's last line opens them. Where the browser keeps nothing for the
  site the choice stays in the tab's `window.name`, so it holds until the tab is closed. On a touch-only
  device (`(any-hover: none) and (any-pointer: coarse)`) the keys are off and the link is not there
  unless the choice was stored as "on".
- A key does nothing with a modifier held, while an input method is composing, behind an open
  dialog, or in a field. A key with nothing to act on says so in `#decision-notice`.
- A never answers. It moves focus to the main answer (`mainAnswer`: the filled button, else
  the first answer) and says which one it is; Enter chooses it. So a slip of
  the hand decides nothing, whatever the card is.
- After N or P focus goes to the new question (`readablestem.focus-decision` in `sessionStorage`).

**What `app.js` adds here.** Everything works without it.

- *The bar follows its form* (`watchEdits`). A `.decide-form` or `.review-form` belongs to the bar
  whose `data-decide-form` names it, or holds its own bar. The script marks the bar `follows` and
  the form `has-bar`, and sets `is-edited` on both while an `[data-edit-field]` differs from what
  was drawn; buttons with `data-when="same"` or `data-when="edited"` show accordingly. A
  `data-needs-edit` button waits for text. A bar with `data-yields` stands back while the form's
  edit box is open. `a[data-opens-fold]` opens the fold it names in the bar's place (`from-bar`).
- *The page region* is scrolled so the selected mark is in its visible part. The window is not
  moved to do it: side by side the pane is as high as the space under the header (`--page-top`,
  measured once, so after scrolling it is about a header's height shorter than it could be).
- *Enlarge* opens a crop in a dialog (without script, the picture itself), and *Fit* or *Zoom in* for the page is
  kept for the tab. A crop box is a tab stop only while its picture is wider than the box. A picture that
  did not load says so and loses its Enlarge.

- *Nothing floats over a form.* The answers stand after the evidence in the flow, so they cover no
  label, field or focus ring.

**Comparing whole pages** (`mode=page`, "Compare with the PDF" on the job page).
Beside the picture of the PDF page (above it on a narrow screen) stands that page as students get it: a
frame of `GET /jobs/{id}/preview?page=N`, which is the student page cut at its page breaks
(`web/page_cut.py`; the cuts are found once for each version, `web/drafts.py`), so Tab and a screen reader
meet nothing but that page in it. "Change page N" is
folded under it.

**"I have read all 6 pages against the PDF"** (`_read_through.html`, `POST /jobs/{id}/read-through`).
Offered on the job page, on the review screen's last panel and beside the last of the compared pages,
once no decision is open; refused while one is, and from a page drawn before the document changed. The
person's own date is stored in the result (`read_through_on`), the student file is made again, and its
statement names it ("Your instructor read this version against the PDF on ..."). It is a review write
(`ReviewEdit`, in the review record), and any later change to the document withdraws it
(`review.store_change`); it can also be taken back. It is the person's own statement: the tool doesn't check it, and the
sentence never says that anything was "checked".

**The student page, words first** (`web/view_pictures.py`). The student file is one HTML file with its pictures
inside, so each paragraph waited for every picture before it. `/view` answers with the same page, but each picture of
8,000 characters or more has an address of its own, when they come to 200,000 characters or more; below that the last
picture would come a round trip later for little gain. The file, the downloads, the exports, `/preview` and the demo
stay whole. On a line of 1.6 Mbit/s the words of 100 pages are complete after 3 to 4 s, not 49, and the last picture
comes about 5% later.

- The cut is made once for each version and kept in memory: 128 MB in all, 32 MB for one document, 5 minutes after it
  was last asked for. While everything kept is in use, the next document is answered whole, as before.
- Two pictures are answered at once. The others wait without a thread or a database connection, so other pages stay
  quick while several people open long documents.
- "Save page as, HTML only" in the browser keeps the words without the large pictures; the Download button is the way
  to keep the file. What is copied out of the page carries the addresses of its large pictures, which end after
  10 minutes: a program that fetches them when it pastes keeps them, another shows gaps later.
- A page printed before its pictures have arrived has their descriptions or gaps in their places. A picture whose
  request fails, or is made more than 10 minutes after the page, shows its description until the page is loaded again.

**Known limits.** The student page at `GET /jobs/{id}/view` (`routes.jobs.view`) is the bare
file with nothing of the app around it: the browser's Back button is the way back. A region's
picture carries a width and height worked out before it is cut (`compare.region_pixels`,
`routes.edits.region_crop_pixels`), but a heading's and a table's edges move to whole lines when it
is cut, so the page moves by that difference once.

**Describe it in words** (`web.review.describe_in_words`, `templates/_describe.html`). An item shown
as a picture (`web.review.can_describe`) can be given words in both views. They become the picture's
alt text on the student page. They are checked like a figure's (`validate.check_alt`) and escaped
where they are written. Describing an item that waits keeps it as a picture, which is the decision;
an empty box takes the description away; accepting or editing the item drops it. The page is still
marked "Not converted", because it is a picture, but it is no longer counted among the ones screen
readers can't read (`pipeline/checked.py`). The words are `Fix.described`, in the snapshot Undo puts
back.

**Notices that name their place** (`web/notice_places.py`). A notice is stored as a code, a page and
an element id. What it is about (the words of an unclear link, a figure's name, a paragraph's first
words) is worked out from the result when a page is shown, for people with access only. The job page
links each to its place. On the review screen they are listed with the optional items, and a notice
about text opens its own panel (`?note=<code>:<element id>`) with the words round it and a form to
change them. Their marks are laid out under the fixes' marks, so a paragraph never takes a click
from an equation inside it. A notice that is a decision stays in the queue, and one about the whole
document stays on the job page.

**The page tools** (`web/page_edits.py`, `routes/edits.py`, `templates/_page_tools.html`). "Change
page N" (`#page-tools`, open after an edit or an error, or with `tools=1`):

- *Change the words.* Every paragraph, list item and heading of the page is a link that opens its
  words. An inline equation reads "[equation 3]", because the tool's own mark for it can't be typed;
  each must stay exactly once, and ⟦ ⟧ are refused. At most 6,000 characters. A link, a color or a
  raised run stays on the words that did not change (`pipeline.text_words.remap_spans`); one whose words
  changed is dropped, and the notice says how many links were.
- *Make it a heading.* Paragraphs only, one line of at most 300 characters, not program code or a
  glossary entry. A level that would break the outline is refused (`heading_levels_that_fit`), and
  later headings are repaired as always. The result has a fix the reviewer made, so it can be made
  plain text again.
- *Make it a sidebar or a quotation* (`action=role`, `page_edits.set_role`): sets `Element.role`,
  offered only where the student page writes a role (`role_blocked`). Neighbors of one role share
  one wrapper.
- *Leave it out of the student page* (`action=leave_out`, `leave_out_block`): one paragraph or list
  item, such as a running head or a scanner's stamp. The element, its fixes and its notices move out
  of `result.elements` into `DocumentResult.left_out_blocks`; every writer and count reads
  `elements`, so none needs a filter of its own. Nothing is deleted, and it can be put back. The
  student page says how many were left out (`checked_words.left_out_sentence`), so the job is not
  reported as fully converted while any is out (`CheckedSummary.all_found_converted`), and the review
  record lists the words. Refused, each with a sentence (`left_out_blocked`): a heading, equation,
  figure or table (each has its own decision), a footnote, a block something links to or an open
  decision points at, a paragraph that holds an equation (too easy to bury its decision), and the
  last paragraph of the document.
- *Split it into parts* (`action=split`, `split_block`), for options that run together in one
  paragraph. The box holds the words with a break before each label found (`proposed_lines`). Only
  breaks can change: every word stays, in order, or it is refused. Each line, at most 20, becomes an
  element of the same kind; the first keeps the id and fix. Refused (`split_blocked`): anything but
  a paragraph or list item, program code, right-to-left text, a block with an inline equation, a
  footnote, or a block something else links to or waits on. Options printed in two columns whose
  lines interleave are cut at the labels with the wrong words, so change the words first.
- *Add something the tool missed.* Step 1 is a plain GET form: a picture or an equation, and the
  region either as percentages of the page or between two of its lines
  (`page_edits.region_between`; the lines win). Step 2 shows the region cut out. A picture becomes a
  figure in the reading order (`reading_order_slot`) with a fix the reviewer made. An equation is
  read by the equation step (`reread.read_equation`), and the answer is always a required decision,
  however confident. Ids are `p3-x1`, at most 30 for a document. An equation inside a line of text
  can't be added this way: its paragraph would have to be rewritten.
- *Leave this page out.* The page moves with its elements, fixes and notices into
  `DocumentResult.omitted`; the student page says so, links to it are taken off, and the job page
  lists `page_omitted`. The last page can't be left out. A paragraph that runs over the edge of the
  page is cut there (`core/page_parts.py`), and putting the page back makes it whole again unless a
  piece was changed meanwhile (`OmittedPage.cut`). A result that doesn't say where the break is
  keeps the paragraph with the page it starts on.

An equation's card also gives the sentence around it with the proposal read aloud in its place, and
a figure's the sentence that refers to it. Where the page's picture is the only evidence, the card
says so (`SplitBuilder.evidence`).

Each of these is a write like a decision: the job row is locked, a `ReviewEdit` stored,
`jobs.html_stale` set (the HTML is made again when asked for) and the version counted. Its
`ReviewEdit.before` holds a snapshot of the elements, fixes, order, omitted pages and notices it
touched (`page_edits.capture`, `restore`), so Undo puts it back exactly; undoing an addition drops
its crop. A document converted again carries text left out and splits over where the new file has the
same words and would allow it (`carry_edits`), and lists the rest. The list view links to each
page's tools.

*What the model costs here.* Marking an equation, reading an equation again and reading a table cell
are the only review actions that call a model. Each reserves its worst-case cost first, against the
day's cap and the job's own (`reread.ReadBudget`, one conditional UPDATE on the job's row). They are
limited to 20 a person in 10 minutes (`abuse.RULES["reread"]`) and one at a time for each person, and
the call is made with no transaction open. A refusal is a sentence on the same page with the form
kept, never an error page. The money of a read whose write was then refused as stale is spent.

#### Notes from the text-layer check (`layer` notes)

`pipeline/page_reader_layer_check.py` (docs/page-reader.md, "The text-layer check") compares the
reader's words with the PDF's own text and leaves a note of kind `layer` where it put a word back,
where a number, sign or unit differs, or where a table's numbers are not those of the lines it cites.
(Whole lines the page lacks are put back as paragraphs of their own: an optional note,
`text.lines_added`, or a decision when their layout is unsure, as maths is, `text.lines_missing`.) Those notes are the
reviewer's: the review screen shows them (`web.reading_chips.layer_notes`, `PageView.layers`), and
they are never written in the student's file (`inline_text.STUDENT_NOTE_KINDS` is the `look` kind
only). The job page says how many pages have one (notice `layer_words_noted`, optional, never a
decision, derived from the stored result by `notices.from_layer_notes`). The page reader's own notes to
the reviewer (`DocumentResult.reader_notes`) are on the job page the same way
(`notices.from_reader_notes`: `reader_noted`, and `reader_noted_exam` for notes that say a test was not
converted as one). A note prints powers and subscripts as plain `x^2`, never as LaTeX.

### The list view (`/jobs/{id}/review/list`)

Every item of the document with its forms, for a person who prefers one long page to one decision at a
time. Its forms send `view=list`, so a decision there comes back to the list. The order is
`#needs-decision` (by kind, `#group-<kind>`; inside a kind the higher risk band first, then page and
reading order), `#optional-checks` (accepted automatically with a note), `#decided` (what the reviewer
decided), `#accepted` (accepted for them) and `#page-changes`. With more than one decision waiting each
is a closed row and the script keeps one editor open at a time. The sections, the bulk offers and the
filter are in one disclosure (`#list-tools`), open only while a filter is in use.

**Parts.** The list is one sequence cut into views of 25 cards (`routes/review.py` `PART_CARDS`; a
heading group counts as its copies, a note or page link as a fifth), because a long document made a
page of 40,000 nodes. The links are plain GETs: `?part=N`, and `?at=<id>` shows the view that holds an
item (`item-<id>`), a heading group (`group-card-<key>`) or a section. Every redirect after a decision,
the notices, the job page and the review screen link with `at`, so a link lands on the item. Counts in
the headings are of the whole document, and every bulk action works on the whole document. Pictures sit
in closed rows with `loading="lazy"`, so one is asked for only when its row is open and on screen.

**Numbers.** Every item is numbered within its kind in reading order ("Equation 3"), so a number stays
the same while the list reorders. An equation carries the number printed beside it in the PDF ("Equation
2.4"), and in such a document one without a number is "Unnumbered equation 3"; if two share a printed
number, all keep their ordinals. Tables carry the number their captions print instead
(`web.review.item_labels`) when every table has a "Table N" caption of its own; otherwise all keep
their ordinals, so no two names clash. A page kept as a picture is named by its page.

**Heading groups.** (Stored results only: since 2026-12-05 the heading step makes no group and no
required decision, ADR 0012.) Repeated headings share a `Fix.group_key` and are one card: accept each at
its proposed level, make them all bold text (reject: the output writes `<p><strong>`), or set one level
for all. The members' own cards are folded inside it for the odd one out. Accepting all leaves out a
heading whose level the output would move and says how many; one level for all is refused as a whole,
with nothing saved, if the output would move it for any of them. Each changed heading gets its own
`ReviewEdit` and the HTML is rendered once. A group decision posts to the same route as a single one,
with the group key (`hg-` and the first member's element id) in place of the element id.

**Pages kept as pictures** for one reason are one decision. It posts with its group key (`pg-` and the
first page's element id), and only "reject" (keep) is accepted: `web.review.apply_review` refuses
anything else for such an item (422), because alt text or "decorative" would take the "Not converted"
mark, or the page, from students. Undo still works.

An item's card has the same parts as on the review screen, from `_review_shared.html`. The proposed
MathML is re-serialized from an allowlisted tree by `web/mathml.py`, never pasted as a string. Headers,
cells and data tables are changed on the review screen, where the page is beside them.

### The output version

`jobs.output_version` (an integer, 1 for the first file) and `jobs.output_changed_at` identify the
file a job holds (WS20.1; the id the page, the About note and the head print is the first six
characters of the job id and the count, `b9487b-12`). One function, `web.output.output_changed(job,
cause)`, is the only code that marks the stored HTML out of date or makes it again for a reason
a reader would see: it counts the change, sets the time and sets `html_stale`. The causes
(`output.CAUSES`): `decision` (a review write of an item, a group or a page group, the
symbol-list and bulk accepts, an undo), `page_edit` (a page edit), `language`, `title`,
`contact`, `rerun` (the worker finished a job that already had a file) and `converted` (the
first file of a job or the sample: sets the time, leaves the count at 1). A write that leaves the
output alone (keeping the document 7 more days, adding or removing a share, a download) does not
call it. The file made at the end of a conversion (`web.finished_page`) and the lazy render of a stale
page (`routes.jobs.current_file`, also the one a new release causes) write the stamp from the job
and do not count. The counter is separate from
`result_version`, which stays what the review forms read; the draft confirm reads this one.

**A decision is one transaction**: lock the job row, refuse a form from an out-of-date page
("Stale tabs"), apply the decision (`web/review.py`), clean and check edits
the way model output is (LaTeX through `web.edit_check`, the equation step's own checks
against the PDF included; alt text through `validate.clean_alt`, then `check_alt`), store
a `ReviewEdit` (its `after` snapshot also records the review version the write made, so
Undo can find the write's edits), set the fix status (`accepted`, `edited`, `rejected`)
and `Fix.reviewed` in `result_json`, mark the HTML file out of date (`jobs.html_stale`)
and count the write (`jobs.result_version`). A failed check re-shows the page (422) with the
reviewer's input as typed and an error summary linked to the field; nothing is saved.

**The file is made again when somebody asks for it**: download, view, the job page's preview, the
Canvas version. Every route that hands out a file or a word about it goes through one door,
`routes.jobs.current_file`: it asks whether this person may take the file (its state, its open
decisions, their role), makes the file again (`pipeline.assemble.render_html`, and its static checks,
`result_json.html_checks`) if it is out of date, asks again, and reads the
bytes, the name, the banner and the draft question from that same row. The render runs with no
lock and no database connection held, and the file is stored only if nothing it was made from
changed meanwhile (the status, the attempt, `result_version` and `output_version` unchanged); otherwise it is made
again from the newer row. The third and last try holds the row's lock, so it always ends with
the current file, and a slow render makes a review click wait only then. A zip asks for each
document in the same way, and leaves out one that stopped being ready while the others were
made. A run of clicks therefore costs one render, not one each, and the figure images in it are kept
per crop (`pipeline.figure_images`, 15 minutes, 64 MB). After a restart, a pause or somebody else's
deletion (which empties that memory) the images are read back from the stored file itself, which holds
every one of them: `jobs.pictures` keeps, for each image, the SHA-256 of its crop and of its bytes in the
file (about 130 bytes an image, no content), so only a picture that changed is encoded again.

A page made by an older renderer is out of date in the same
way: the page carries the render version in its head (`<meta name="readablestem-render">`,
`pipeline.assemble.RENDER_VERSION`, raised with any change to the sheet, the markup, the
student words or the speech rules), and `current_file` makes a stored page with none or an
older one again from the stored result, once, so a fix reaches documents converted before
it. Usually nobody waits for that: from ten minutes after a release starts (`OLDER_FIRST_S`: a bad one can be
rolled back first) an idle worker makes these files again, the document last
opened or finished first, one at a time in a confined child (`Worker.remake_older`). It starts one only
when no job is queued or running and 5 GB of memory is free, and a job queued meanwhile ends it within half a
second, or about a second if the file is just being stored. It stores as `current_file` does
(`output.store_file`), and moves no date, version or event. It leaves to the first view a
file that a decision left out of date, one it could not make (`older_page_not_remade`; tried once
for each start), and one whose new file would change what the document list says of it. A renderer never makes
again a file of its own version or a newer one, so two releases that run side by side do not undo each other's.
The stored elements and decisions are not touched, with one exception: a figure stored
as decoration without evidence becomes the required decision
it would be today (`decoration.settle`, docs/output.md "Decoration"), since its page now
says "Figure not described". Accepting a decorative figure, or saving one with
"Decorative" checked, stores the reviewer as its evidence (`FigureFix.decoration` `person`).

- **Accept by a reviewer** keeps the status `accepted` (the proposal is used as it is) and sets
  `Fix.reviewed`, so the record and the output's About section can tell a person's yes from an
  automatic one.
- **Cleaning.** A reviewer who pastes `$v_f = v_0 + at$` gets `v_f = v_0 + at`, and
  `50% of g` is stored as `50\% of g` (a bare `%` would make the converter drop the rest
  of the line). Alt text loses invisible format characters (bidi controls, zero-width
  spaces), so what is stored is exactly what `check_alt` judged.
- **Heading levels.** Only `1` to `6`. The output never skips a level (`assemble.Outline`,
  docs/output.md "Headings"), so a level more than one below the heading before it would be stored as
  one level and shown as another. It is refused with the levels that fit; the first heading may take
  any. Rejecting or changing a heading can move later ones, so accepting, as well as saving, refuses a
  proposed level the output would move. A decision that moves other headings says which. Stored levels
  are not rewritten: restoring a rejected heading puts its children back where they were.
  `web.review.heading_places` is the one pass that gives every heading's written level; a test checks
  it against the assembler's output for every outline of up to four headings.

After a decision on the list view the browser is redirected (303) to
`/jobs/{id}/review/list?at=item-<id>#item-<id>` of the next item still waiting, wrapping round to the
first, or to `#review-progress` when none are left. The landing item has `tabindex="-1"`, so the next
Tab reaches the link in the notice.

**No unconditional bulk accept** (removed 2026-10-09). Accepting every proposal above a confidence,
or every remaining heading, took decisions without anyone opening them, and every decision asked for
could change what a student reads. A POST with a kind (`equations`, `figures`, `tables`, `headings`) in
place of the element id is a 404. Two bulk actions exist, each limited to items no check found fault
with and each shown before it is done: the clean tables (`POST /jobs/{id}/tables/accept-clean`, "Rough
edges" under the table card) and the one below.

#### Review at scale (`web/bulk_accept.py`, `routes/bulk.py`)

Two kinds of decision wait only because the model was not sure enough to accept them itself, while
every automatic check passed (`bulk_accept.is_bulk_candidate`):

- *equations* still undecided (`needs_review`) with a usable proposal, no failed check of any kind, no
  reason code, and not in a group;
- *figures* in the same state with a non-empty alt text, not marked decorative.

Anything else is left for the reviewer: a failed check (even a warning), an item already decided, a
heading group, a page kept as a picture, a table, a heading, and whatever was asked in bands 1 to 3
(`core.triage.risk_rank`, `review.asked_in_a_high_band`), because a reading made again
(`page_edits.read_again`) keeps the band of the failure it replaced and can pass every check. A kind is
offered only when `MIN_OFFERED` (2) items qualify.

*The page.* `GET /jobs/{id}/accept/{equations|figures}` lists `bulk_accept.PAGE_SIZE` (20) items a
page (`?page=`), each picture beside the proposal, with a checkbox that starts selected and a link to
decide it on its own. Looking writes nothing. The form posts the review version, the selected ids
(`ids`) and every id listed (`shown`), and only those that are still candidates are accepted
(`accept_all(..., only=ids)`): nothing on another page, since a person who has not seen an item has not
been asked about it. Items left out come back cleared (`?out=`). A form without `shown` accepts every
id it sends, and one with no `ids` at all (a script) every candidate.

*The decision.* `POST /jobs/{id}/accept/{kind}` goes through `routes/edits.write_review`: lock the job,
apply an ordinary Accept to each item (`web.review.apply_review`, so every rule of a single accept
holds), one `ReviewEdit` per item with the kind under `bulk` in its record, one write
(`result_version` + 1), one re-render, one Undo. A document changed since the list was drawn is refused
with a 409 and nothing is accepted.

*One scale for the pictures (F-067).* Every crop on the review screens goes through one macro
(`templates/_crop.html`, `crop_image`), at the size its element has in the page, from `element.bbox`
and not from the file (`routes/review.CROP_PX_PER_PT`, 1.5 CSS px a PDF point), so crops can be compared
by size whatever resolution they were cut at. A crop wider than its column scrolls inside its own box
(`.crop-scroll`), which `app.js` makes a tab stop only while it scrolls; without the script every box
is one.

*Filter.* A plain GET form on the list view: `?kind=figures&page=2` keeps the decisions of that kind on
that page; a group matches every page it is on. It returns to `#filter-result`, a `role="status"` line
that takes focus. A decision made in the filtered list comes back to it (hidden `flt` field;
`routes/review.keep_filter`). An unknown kind or page is ignored. Filtering only hides cards; the bulk
actions always cover everything that qualifies.

*Problem reports (SW25).* Every card ends with a link to `/jobs/{id}/report?item=<id>`
(`templates/_report_item.html`, `web/report_item.py`; only the two ids are in the address), and a
stopped job has one without the item. The routes are `web/routes/reports.py`, the rows `web/reports.py`
and the table `reports`.

| Route | Who | What it does |
|---|---|---|
| GET `/jobs/{id}/report?item=` | owner, or a person shared with at Review | The form: what is stored, who reads it, how long it is kept, and a text of at most 1,000 characters (optional) |
| POST `/jobs/{id}/report` | the same | Stores one row (CSRF, one-submit rule, `report` limit: 5 per 10 minutes per account), then 303 back to the item or the document with a reference number |
| GET `/admin/reports` | admins | Open reports first, oldest first, then closed; ids, code, version, sender, the text escaped (never a link) |
| POST `/admin/reports/{id}/close` | admins | Closes a report |

A row holds the kind (`tool`), the sender (deleted with their account), the job id, the item
id, the item's kind and page, the stored failure code and pipeline version, the typed text,
a status and two dates. The kind, page, code and version are read from the stored document on
the server, never from the form. No picture, no item text, no reply address. Retention
(`ops.retention`): with the sender's account; 30 days after it is closed
(`reports.CLOSED_DAYS`); 180 days after it was made whatever its state (`reports.MAX_DAYS`).
The privacy page states both numbers from the same constants, and `ops.launch` checks the
rendered text.

*Messages.* `web/messages.py` maps every `(Check.name, Check.code)` pair and every
`Fix.reason` the pipeline can emit to one plain sentence that says what is wrong and
what to look at. `tests/test_web_review_messages.py` collects the codes from the
pipeline's source with `ast` (not from a hand-kept list), so a new code fails the test
until it has a sentence, and a sentence whose code no longer exists fails it too.

#### Symbols in handwritten equations (`web/inventory.py`, `routes/inventory.py`, H11)

A letter misread once is usually misread everywhere: an `x` read as `X`, a `p` read as `\rho`. The
Symbols screen (`/jobs/{id}/symbols`) shows that pattern and fixes it at once. The review screen and
the list view link it while the document has handwritten equations.

*What it lists.* Every equation item read from an image page (`IMAGE_PAGE_REASON`) that has a
proposal, except on a page measured as a scan (`PageType.kind` `scan_*`: printed, not handwritten).
Typed documents are not listed: their letters come from the PDF's text layer. Math inside a paragraph
read from a page image is part of that paragraph's text and is not listed. A symbol is found in the
proposal's LaTeX by token: a letter, a Greek or similar command, and the digits and bars that can be
taken for a letter. Words inside `\text{}` and similar commands are not symbols. The look-alikes are
`inventory.FAMILIES` (x X × χ, p P ρ, l 1 I | ℓ and so on). Places in equations already decided are
listed and never changed.

*The change.* One form per symbol: a select with the other symbols of its family (the server refuses
anything else) and a checkbox per place (`include`, sent with `places=chosen`), each selected until
the person clears it. `exclude` is the same choice the other way round, for a script. The forms work
without JavaScript; `app.js` says where the change lands from `data-symbol-to`,
`data-symbol-affect` and `data-symbol-count`. `POST /jobs/{id}/symbols` goes through
`routes/edits.write_review`: the job is locked, the review version must be the one the page was drawn
at, and each equation still waiting is checked the way an ordinary edit is (`web.edit_check`: the
LaTeX must convert and must not differ from the PDF's text where that changes the meaning). One that
fails is left as it was and counted in the notice; the others change. It is one write, one re-render,
one `ReviewEdit` per changed equation with action `relabel` and the mark `symbol_inventory`, one row
on the review record and one Undo, which returns to this screen.

*It never accepts.* A handwritten equation is a required decision (ADR 0007, point 12). The change
edits the proposal only: the status, `review` and `reviewed` stay, and the checks that made the item a
decision (`image_page.*`) are kept next to the new checks of the changed LaTeX.

`tests/test_web_inventory.py` and `tests/test_web_inventory_browser.py` cover it.

## The demo and the public pages

`DESIGN.md` records the visual system; `/style` (dev and test only) shows every component. A public
page sets `body.mode-read`. `_contents.html` is the "On this page" list of the long ones: each page
names its own headings' ids there, so an id and its entry change together. On a phone the list is one
closed row (`<details>`); from 40 rem the stylesheet shows it open, with no control.

**The stored demo** is three committed files in `web/demo/`: `report.json` (the result),
`index.html` (the page) and `source.pdf`. `/demo`, `/demo/listen`, `/demo/compare`, the sample
document and the landing page's table of what a screen reader says all come from them. No page asks a model.

`/demo/compare` shows the parts named at the top of `routes/demo_compare.py`: `PAGES` (pages of the
PDF). "What a screen reader says" takes every numbered equation and every figure of the result, and the
landing page's heading, so nothing is chosen for it. The page's text says nothing about the document that is not
read from the result. Its pictures (2.4 MB) are drawn while the image is built (`readablestem ops demo-pictures`
in the Dockerfile) by the code and the MuPDF of that image, and are never committed, so they cannot be out of
date. The build fails when one cannot be drawn. A picture that is not there, as in a checkout, is drawn by the
first request for it. The parts of the page are made by the first request and kept in memory, once however many
ask at the same moment (`web/once.py`); only the pictures the page shows have an address. The converted side is the demo's own HTML under the demo's own
stylesheet, held to its box. A page the result no longer has makes
`tests/test_demo_compare.py` fail.

`/demo` and `/demo/compare` are the same for every signed-out visitor until the server restarts, so each is
made once and kept (`AppContext.fixed_pages`; `fixed` of `public_page`). A new demo file, or a changed
stylesheet on `/demo/compare`, shows after a restart.
The other public pages are not kept: some depend on what the sandbox probe finds after the start.

**Before the port opens** (`web/warm.py`), `readablestem serve` loads every template and builds every route, so
the first person on each kind of page does not wait for that. The templates are compiled while the image is
built (`readablestem ops page-templates` in the Dockerfile), which fails when one does not compile. Loading
them takes about 0.2 s of the start, logged as `pages_warm`. Compiled code that is missing, damaged or of another text is not used:
the template is compiled again (some damage is logged as
`compiled_template_unreadable`). A template that cannot be
compiled at the start is logged (`template_broken`), and only its own pages fail. A checkout has no compiled
templates and compiles each at first use.

After converting the demo again (`readablestem demo build`, [eval.md](eval.md) "Public demo"):

1. Run `tests/test_demo_compare.py`. If it fails, choose new `PAGES`. Look at the page
   either way: the choice is editorial.
2. Run `scripts/hero_assets.py --font` and commit what it writes. It names the pieces it uses by their
   ids.
3. Commit, then run `scripts/page_dates.py` and commit `page_dates.json`.

**Search engines and AI crawlers.** `PUBLIC_PAGES` in `web/seo.py` is the one list of public pages:
path, title, blurb and the files the page's text comes from. The sitemap, `/llms.txt` and the
structured data read it, and every other page is `noindex`. A page's date is in
`web/page_dates.json`, written from `git log` by `scripts/page_dates.py` (the Docker image has no
`.git`); run it after changing a page's text. `tests/test_web_seo.py` fails when a page's files
changed after its date. It needs the full history, so it is skipped in CI's shallow checkout: run
the full suite locally before a release.

**One text for each fact.** Pages that state the same fact include the same file, so they cannot
disagree; change the file, not the page. `_who_holds.html` (who holds what and for how long, one list
per company, from `web/recipients.py`: the offices page, `/security` and both downloadable summaries),
`_retention_table.html` and `_deletion_rules.html` (when a document goes), `_vendor_line.html` (who
receives an upload), `_whole_pages.html` (the December 2026 results), `_new_account_pages.html` (a new
account's day, from the money it may spend, `deps.open_allowance`), `_handwriting_accuracy.html`. The
landing page and the offices summary type part of the December results themselves, and all three take
their numbers from [eval-whole-pages.md](eval-whole-pages.md): change them together.

**The landing page's evidence.** The table "what a screen reader says" and the example question are
built by `scripts/hero_assets.py` from `web/demo/`: crops of the PDF page, what its text layer says,
the stored MathML and readings, and a font subset, written to `web/static/hero/` and `vendor/fonts/`.
Run it again when the demo is converted again. The icons and the social card
are drawn from `web/static/icon.svg` by `scripts/brand_icons.py`, offline; run it after a change to
the mark, the accent or the card's words.

## Security headers

Every response (`web/security.py`):

```
Content-Security-Policy: default-src 'self'; img-src 'self' data:; style-src 'self';
  script-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none';
  form-action 'self' https://accounts.google.com https://login.microsoftonline.com
X-Content-Type-Options: nosniff
Referrer-Policy: same-origin
X-Frame-Options: DENY
Cross-Origin-Opener-Policy: same-origin
Cross-Origin-Resource-Policy: same-origin
Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=()
Cache-Control: no-store            (everything except /static/; page images:
                                    private, no-store)
                                   (/static/: public, max-age=31536000, immutable for
                                    hashed names and vendor/ files, public, max-age=3600
                                    with an ETag otherwise; /demo: public,
                                    max-age=3600 with an ETag and 304s;
                                    /demo/pictures/: public, max-age=3600; the pictures
                                    and stylesheet of /demo/compare: public,
                                    max-age=86400, at addresses that change with the
                                    demo's files)
Strict-Transport-Security: max-age=31536000; includeSubDomains   (production only)
```

Four public pages (`/`, `/demo/compare`, `/privacy`, `/limits`) are the exception to `no-store` for a visitor
who is signed out and has no flash message: they answer
`Cache-Control: public, no-cache` with an `ETag` (`cached_html` in `web/assets.py`, called
from `public_page` in `routes/pages.py`) and a 304 with no body for a matching
`If-None-Match`. Any other visitor, or a page that printed the CSRF token, gets the normal
`no-store` render. `/favicon.ico`, `/apple-touch-icon.png` and `/demo/source.pdf` answer 304 from the file's own
validators (`fixed_file`).

**Addresses that do not exist.** Scanners ask for thousands of them, up to 2,000 a minute. A signed-out
visitor's error page is the same for everybody, so it is drawn once for each kind of address (the
status, the section of the site, the part whose page says something of its own) and kept in memory
(`_on_http_error` in `web/app.py`); what is kept does not grow with the addresses asked for. An
address whose first part no route has (`/wp-login.php`) is answered before the router looks for it
(`UnknownAddressMiddleware`). Someone signed in, or with a notice waiting, gets a page drawn for
them. Nobody is slowed down or turned away.

**Compression** (`CompressionMiddleware`, outermost): gzip for text types (HTML, CSS, JS, JSON,
XML, SVG) between 1 KB and 8 MiB with a known length, when the browser sends
`Accept-Encoding: gzip`; the answer carries `Vary: Accept-Encoding`, and an `ETag` becomes weak
(`W/`). Fonts, images, PDFs, downloads and streamed answers are left alone. A page's CSRF token is
masked anew for each answer (BREACH, in [security.md](security.md)). An answer with `Cache-Control: public`
(the demo, the public pages, the stylesheets and scripts) is compressed once and its copy kept, found by the
hash of its bytes; the copies hold 4 MB at most. On the landing page: 19,195 to
5,408 bytes; `app.css` 108,117 to 23,542.

**Image sizes.** A stored crop is drawn with `width` and `height` made from the PNG header
(`views.crop_sizes`; `crop_shown_size` in `routes/review.py` puts every crop of the review at one
scale), so the page does not move when it loads. Images cut on request (region images, the job card's example) have no known
size until the render child makes them and are not sized.

`form-action` names Google's and Microsoft's sign-in hosts because the sign-in buttons
are forms whose answer redirects there, and browsers check `form-action` on that
redirect too.

Request bodies are capped at 1 MiB while they stream in (`RequestSizeLimitMiddleware`),
before any form is parsed: Starlette's multipart parser has no limit on file parts, and
CSRF can only be checked after parsing. The upload route is exempt because it enforces
its own `MAX_UPLOAD_MB` limit the same way.

Sign-in starts and callbacks and uploads are rate limited per address (and
uploads per person) in memory (`web/abuse.py`; the numbers are in [security.md](security.md)).
The address is read from `X-Forwarded-For` counting `TRUSTED_PROXY_HOPS` entries from the
right; more entries than `TRUSTED_PROXY_HOPS + 1` logs `proxy_hops_unexpected` once (counts only). A person may have 30 documents waiting or running (10 for an account made by open sign-up) and 40 kept at once.

The converted document (`/view`, `/download`, `/demo`) gets its own policy instead:
`sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'`. It may carry
inline styles and data: images, and the sandbox stops it running scripts, submitting
forms or reading our cookies. `/jobs/{id}/preview` is the same document for the job page's frame
(`PREVIEW_HEADERS`): the same policy with `frame-ancestors 'self'` and `X-Frame-Options: SAMEORIGIN`,
the one address of the site that may be framed, and only by our own pages. When `/view` gives its
pictures addresses, `img-src` names those of that one answer too (`security.view_csp`).

The app pages have no inline scripts or event handlers, and one inline style: the marks' rules of
the review screen, allowed by their hash in `style-src` of that answer alone ("The marks' rules"; a
test scans the templates, another compares the hash). htmx is vendored at `web/static/vendor/`
(version, hashes and license in its README) and configured to need no `eval`, inject no `<style>` and keep no history cache.
Static files are cached for a year under names that change with their content: pages ask
for `/static/app.<12 hex>.css` and `.js` (`web/assets.py`, `static_url`; the hash is the
file's SHA-256, read again only when the file changes), `vendor/` files carry their version
in the name, and anything else is kept for an hour and then checked with its ETag (304, no
body, when nothing changed). The demo (688 KB) is the same for
everyone, so it carries an ETag (a hash of the body) and `max-age=3600` too (`assets.cached_html`);
only pages of a signed-in person stay `no-store`. The math font is sent as
WOFF2 (392 KB, against 733 KB for the OpenType file kept beside it). Our own script, `web/static/app.js`, places error summary links (below), shows times in
the reader's time zone ("Times"), checks a chosen upload before it is sent ("Uploads and
limits"), shows the questions after a download, and adds the review screen's
enhancements (scrolling the page image to the selected mark, keyboard shortcuts that can be turned off,
drafts kept in the tab; see "Review screen").

## Accessibility of the app itself

Server-rendered pages that work without JavaScript. Every page has a skip link, one `<main>`, a
labeled navigation, a unique title (prefixed "Error:" when a form has errors), a label on every
control, error summaries linked to fields, visible focus rings, and status written in words, not
color alone.

**Polling** (`web/poll.py`). htmx asks for a fragment every 3 s: the job's status and, separately, its
list of steps; My documents and a course while something converts; the batch page. An unchanged fragment
is a 204, and a fragment address opened by itself redirects to its page. A hidden tab does not ask, with
one exception: the job's status, at most every 15 s, while the notice below is on and the browser allows
it. A poll is given up after 10 s without its answer, so a connection that died does not stop the next
one. After each one given up the next has twice the time, up to 60 s, and it keeps twice what a slow
answer took, so a slow server's answer still arrives. No other request has a limit. The job page's
status region is a polite live region that changes per step, not per element; the counts are in the list
of steps outside it. While htmx polls, the fragment carries a `<title>` that htmx moves into the
document title.

**When a job finishes** the region says so, and the heading and the body of the page are swapped in
the same answer ("The job page"). The page is not reloaded under the reader, which would send a
screen reader back to the top. The fragment of a finished job carries `data-finished`, `data-title`
and `data-summary`: `app.js` sets the tab title from the second and, if the person asked for it on
that page, shows one browser notice with the third when the tab is in the background. The browser's
permission question is asked only when the button is used. Nothing is sent to the server, and there is
no email: the app has no mail provider in production.

**A poll that fails** (the server cannot be reached, or answers an error) is said once, in the page's
polite live region (`_poll_failed.html`, `app.js` "The requests a page makes by itself"); the next poll
that succeeds hides it. A poll given up may only be slow, so silence is said once one was given up after
40 s: normally the third in a row, after about 70 s. Coming back to a tab that asked while it was hidden starts over: it asks at once or
within 3 s, and a failure is said again.

**Without JavaScript** the status page does not reload by itself, because a reload the user did not
choose sends a screen reader back to the top each time (WCAG 2.2.1, failure F41). It has a link that
refreshes the status and, inside `<noscript>`, an opt-in link to `/jobs/{id}?auto=1`, which adds a
15 s `<noscript>` meta refresh until the job finishes.

**Focus.** After a failed form the error summary takes focus (`autofocus` on a `tabindex="-1"` box, so
it works without JavaScript), and so does the first one-time notice after a redirect, because a live
region present at page load is not announced. A redirect that names a fragment must name a focusable
element: the browser skips `autofocus` when the address has a fragment, which is why the page tools
redirect to `#page-tools-summary`.

**Links into a closed section.** A section inside a closed `<details>` cannot be scrolled to, so
`openAround()` in `app.js` opens every `<details>` around the address's target, at load and on
`hashchange`. Every link may therefore point into a fold (`/jobs/{id}#sharing-heading`). Without
JavaScript the browser goes to the page and leaves the fold closed.

Following an error summary link would scroll the control to the top of the window and
cut off its label, hint and error message. `app.js` (as the GOV.UK error summary does)
scrolls the start of the field's `.field` wrapper to the top instead and focuses the
control without scrolling again. When the field is taller than the window (400% zoom) the focused
control stays in view with as much of the field as fits above it. Without JavaScript,
`scroll-margin-top` on form controls keeps the label in view on wider screens.

**The tests.** `tests/test_web_keyboard_browser.py` is the keyboard-only walk (helpers in
`tests/fixtures/web/keyboard.py`): it presses Tab and Shift+Tab through every page of the app
at 1280, 390 and 320 CSS px and checks the skip link, that every stop is in the window, shows a
focus ring, is not covered and has a name, and that Tab reaches every control with no trap; then it
does the main flows with keys alone and checks where focus lands after each redirect.
`tests/test_web_focus_style.py` checks the ring's colors from the stylesheet, and
`tests/test_web_review_split.py` the contrast of the review screen's marks and text. The axe scans run
the WCAG 2.2 AA and best-practice rules; the table under "Tests" says which file covers which pages.
No test applies the WCAG 1.4.12 text-spacing override. What they cover and do not is in `docs/acr/`.

## Privacy

- Logs carry event names, ids, counts, costs and category codes only
  (`web/logsafe.py`). Exceptions are logged as their type and code location, never their
  message, which can quote document text. `SafeErrorMiddleware` turns any unhandled
  error into a plain 500 page so the server never logs the message either. The fixed 500 and 503
  pages (`templates/500.html`, `503.html`, read as they are by `app._static_error_page`) carry the
  wordmark, My documents, the status page and a contact link (the settings' `CONTACT_EMAIL`);
  the 404 says what a missing document or course can mean without saying which. A test runs
  upload, conversion, review and failure with marker strings in every kind of content and
  checks none reach the logs.
- File names, emails and document content are not written to logs or error codes; the
  file name is shown only to its owner and deleted with the job.
- Sign-ins that are refused (not allowlisted in allowlist mode, blocked, turned away because
  the day's accounts are used up), and Microsoft sign-ins from directories that are not set
  up, are not stored. With open sign-up the first sign-in of a verified address makes an
  account (email, name, last sign-in), which the person can delete from `/account`. For
  people with an account the sign-in identity (provider, issuer, subject id and, for
  Microsoft, the directory id) is kept with the account and erased with it.
- Request tokens (`request_tokens`, "Forms: the one submit rule") hold a random token, the
  form and the outcome of the request (status, redirect target, the one-time notices), no
  document content; they go at sign-out, with the account, and after 7 days at the latest.
- Usage events are content-free and pseudonymous (see "Usage events"); the privacy page
  has one line on them (its final wording is Harish's) and admins see them per day and
  per pseudonym only.

## Database and migrations

Schema: `web/db.py`. Migrations: `migrations/` with `alembic.ini` at the repo root. The
URL comes from `DATABASE_URL` (or the settings, which read `.env`).

Besides jobs and their children, the schema holds a user's courses and their notation
entries (user content), content-free usage events, sign-in identities and the daily
counters. `readablestem users delete` and the
account's own "Delete my account" erase a person through `ops.retention.erase_user`: every job
(counted first), then every row of every table that holds their user id, then the account; a
test fails when a table with a user id is added without it.

- Dev and test create tables directly on start-up. Production refuses to start when the
  schema is missing or behind this release's migrations: run `uv run readablestem db
  upgrade` (same as `uv run alembic upgrade head`) before deploying. A schema at a
  revision this release does not know (a newer release migrated it) is accepted and
  logged as `schema_ahead`, so traffic can roll back to an older revision; see
  deploy.md, "Roll back".
- Every wait on Postgres has an end (`db.POSTGRES_BOUNDS`): 10 s to connect, TCP
  keepalives that find a dead connection within about a minute, 15 s for a row lock
  (`lock_timeout`), 10 minutes for a transaction left idle. A request or job step that hits
  one fails alone instead of holding a connection for ever.
- A request holds one database connection at a time. One that held a connection and asked the
  pool for another would wait for a request that does the same: ten of them (`make_engine`)
  stop every page for 30 seconds. So code that runs inside a session reads over that session's
  connection (`db.read_scope`), and what must commit on its own, such as a hold on the day's
  money, is done with no session open. `tests/test_audit_authz.py` walks the routes for it.
- A request that draws a document holds no connection while it draws (`web/drawing.py`): a 100-page
  document takes seconds, and ten such requests would stop every other page. It waits for a turn,
  reads what the page is made from, gives the connection back and draws. In the web process two long
  documents and four short ones are drawn at once; short is up to 20 pages with up to 4 MB of stored
  pictures, about half a second, so nobody waits for it behind somebody else's large ones. One
  request waits 60 seconds in all, also for another request that draws the same draft; then it gets
  the same page as one that finds no connection. At most 16 requests wait at once, and 8 more for a
  short document's turn. Of several that find a file out of date one makes it and the others take
  the stored one after it (`jobs._remade`). One that finds no place to wait is refused, except for a
  file that only an older renderer made, which is served as it is stored (one page of it, for the
  review screen, is refused), and for a page whose pictures another request is cutting out, which is
  served whole. After the drawing the document, the right to it and its state are asked for again
  (`current_file`). Only a request that locked its document's row keeps the connection: a new title,
  contact or language, and the third try of `current_file`.
- SQLite has no row locks. A read that asks for one (`with_for_update`) begins its
  transaction with `BEGIN IMMEDIATE`, which takes the database's write lock, so two writers
  that read a row before changing it run one after the other, as on Postgres; two review
  tabs both save. Plain reads begin no transaction and never wait on a writer.
- A local SQLite database made by start-up cannot then be upgraded with Alembic (its
  tables already exist). Delete `.local/readablestem.db` if you need to test migrations.
- New migration: change `web/db.py`, then
  `DATABASE_URL=sqlite:////tmp/empty.db uv run alembic upgrade head` followed by
  `DATABASE_URL=sqlite:////tmp/empty.db uv run alembic revision --autogenerate -m "..."`,
  and review the file. `tests/test_web_migrations.py` and `tests/test_web_postgres.py`
  check that the migrated schema matches the models on SQLite and Postgres.

## Tests

| Command | What runs |
|---|---|
| `uv run pytest tests/test_web_*.py` | Offline web tests (SQLite) plus the Postgres ones when a server is available |
| `uv run pytest -m postgres` | Postgres only: spend and quota under 20 threads, SKIP LOCKED with two workers, migration check, first sign-ins of one identity under 20 threads (`tests/test_web_auth_postgres.py`) |
| `uv run pytest tests/test_web_auth_microsoft.py` | Microsoft sign-in against a fake identity platform (`tests/fixtures/web/oidc.py`: keys made and tokens signed in the test, served to Authlib through an httpx mock transport): every ID-token check, tenants, linking, identities, sessions |
| `uv run pytest tests/test_web_open_signup.py tests/test_web_open_signup_providers.py tests/test_web_open_signup_migration.py` | Open sign-up: the setting, who gets in (never invited against blocked, in both modes), tiers, the daily cap on accounts and the per-address rule, the page and model-read quotas by tier, the admin page and block, deleting an account, Google and Microsoft sign-in with open sign-up, the migration up and down with real rows |
| `uv run pytest tests/test_web_account_tombstones.py tests/test_web_spend_holds.py` | Deleting an account is not a reset (the day's pages, reads and place come back with the address; the record is a hash, one day long, purged), and spend holds do not outlive their process (recorded per hold; released by job on lease expiry, by age at start-up, once, under a race) |
| `uv run pytest tests/test_web_open_spend.py` | The open spend pool on SQLite (one conditional UPDATE, 20-thread and mixed-thread races, settling, midnight, the first-row case) and what the app and worker do when it is spent |
| `uv run pytest tests/test_web_signup_copy.py` | The public pages in both modes: no invitation wording with `SIGNUP_MODE=open`, the old wording unchanged without it, and the `launch-check` wording checks |
| `uv run pytest -m browser tests/test_web_browser.py` | Chromium: CSP, htmx polling, no-JS flow, the one-page summary in print |
| `uv run pytest -m browser tests/test_web_auth_browser.py` | Chromium: the sign-in pages with Microsoft set up (axe, 320 px reflow) and the whole Microsoft round trip under the real CSP |
| `uv run pytest -m browser tests/test_web_open_signup_browser.py` | Chromium, open sign-up: the account, delete-confirmation, blocked, sign-ups-full, sign-in, privacy, terms and limits pages and the admin page with blocked accounts pass axe (WCAG 2.2 AA and best practice), reflow at 320 px, and deleting an account works without JavaScript |
| `uv run pytest tests/test_web_review_bulk_accept.py` | Review at scale: bulk accepts (states, CSRF, ownership, stale, Undo), the filter, report links, leave-a-page-out |
| `uv run pytest -m browser tests/test_web_scale_browser.py` | Chromium: the new controls by keyboard, axe at 1280 and 320 px, forced colors and reduced motion, target sizes, the finish notice with a stubbed Notification |
| `uv run pytest -m browser tests/test_web_review_split_browser.py` | Chromium: the review screen (axe at 1440 and 390 px, reflow, target size, no-JS completion, focus, shortcuts, forced colors) |
| `uv run pytest -m browser tests/test_web_review_figures_browser.py` | Chromium: the figure card with a long description and a data table (axe at 1440 and 390 px, as shown, and after a refused edit; no sideways scrolling at 320 px, and every number in a six-column table on one line; "Remove the data table" without JavaScript) |
| `uv run pytest tests/test_carry_edits.py tests/test_web_carry_edits.py` | Edits carried to a revised file or a document tried again: words, headings, pictures and equations added, pages left out, descriptions; carried only onto an unchanged item (rules on small results, then the whole path with real PDFs and renders) |
| `uv run pytest tests/test_web_edits_record_exports.py` | Every new edit on the review record (who, when, what), every edit route marking the file out of date, and download, view, Canvas, cartridge, download all and the record making it again |
| `uv run pytest tests/test_web_office_upload_together.py` | Word files among several files, a large Word file kept for choosing its pages, Word as a revised version, the time budget of one upload |
| `uv run pytest tests/test_web_record.py` | The review record: the page and the CSV, decisions with who and when, what was not checked, no "certification", owner only, nothing changed by asking, formula-safe cells |
| `uv run pytest tests/test_notation_suggest.py tests/test_web_course_suggestions.py` | Notation suggested from documents: what is found and guessed, the course and job pages, checking and meanings, ownership, CSRF, skipped duplicates, logs without symbols |
| `uv run pytest tests/test_web_courses.py` | Courses and notation: ownership (404), CSRF, every accepted symbol form and the errors, the upload's course, the worker's options, the review card and "remember", logs without course content, erasure |
| `uv run pytest -m browser tests/test_web_courses_browser.py` | Chromium: axe on every courses page and error state, the upload choice, the job page and the remember offer; 320 px reflow; the whole flow without JavaScript |
| `uv run pytest -m browser tests/test_web_job_page_browser.py` | Chromium: the job page in each state (axe at 1280 and 320 px, reflow, htmx steps outside the live region, draft and language without JavaScript, the one-click download) |
| `uv run pytest -m browser tests/test_web_ux_browser.py` | Chromium: My documents, the posting help, the questions after a download, the deleted-document page and the usage tables (axe at 1280 and 320 px, reflow, no-JS), local times, the upload check, the list refreshing with focus kept |
| `uv run pytest tests/test_page_types_pipeline.py` | Hidden text and kept pages through layout, the pipeline and the app (synthetic fixtures, offline model client): handwritten and scanned PDFs refused before any quota, the job page's outcome, one card per group on both review screens, one click keeping every page, a refused action |
| `uv run pytest -m browser tests/test_page_types_browser.py` | Chromium: a course PDF with typed, handwritten and scanned pages (axe at 1440 and 390 px before and after the pages are kept, 320 px reflow, the group decision without JavaScript) |
| `uv run pytest -m browser tests/test_web_review_ux_browser.py` | Chromium: the UX review fixes (axe at 1280 and 320 px in each new state, reflow, keyboard flow, the live check, stale tab, Undo and "Use my edit anyway" without JavaScript, drafts kept across a session ending) |
| `uv run pytest tests/test_web_carry.py tests/test_web_retry.py tests/test_web_parts.py tests/test_web_ranges.py tests/test_web_multiupload.py tests/test_web_sample.py` | The jobs work: decisions carried to a revised upload, trying a document again (the real pipeline with a model that stops answering), large files in parts, several files, the course page and the zip, the sample document |
| `uv run pytest -m browser tests/test_web_jobs_browser.py` | Chromium: the new pages in each state (axe at 1280 and 375 px, no sideways scrolling at 320 px, keyboard flows) |

Postgres tests use `TEST_POSTGRES_URL` if set (CI service container), else start an
embedded server from the `pgserver` dev dependency (Python 3.12), else skip. Browser tests
need `uv run playwright install chromium`; axe-core is downloaded once from the npm
registry, checked against its published integrity hash and cached in `.cache/axe-core/`.

Most of these tests monkeypatch the other work packages' functions the web app calls
(`pipeline.validate`, `pipeline.speech`, `pipeline.assemble`, `ops.aggregate`,
`ops.retention`) and pass a fake converter and model client to `create_app`. Two files
run the real thing with the offline model client: `tests/test_web_pipeline.py` drives
`tests/fixtures/layout/worked_example.pdf` through upload, worker, review, aggregation and
deletion (the stored HTML equals a review re-render, crops are keyed by element id, an
inline equation edited in review stays in its paragraph), and `tests/test_web_outcomes.py`
covers budget stops, scanned pages and removed users with `pipeline.run.convert_pdf`
(`tests/test_page_types_pipeline.py` does the same for handwritten and scanned pages).
