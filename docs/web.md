# Web app

The hosted beta: an instructor signs in with Google or a university Microsoft account,
uploads a PDF, watches it convert, reviews the uncertain fixes and downloads one
accessible HTML file. One FastAPI process serves the pages and runs the background worker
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

`readablestem serve` runs `uvicorn readablestem.web.app:create_app --factory`. Options:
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
| `EMAIL_LOGIN_ENABLED`, `EMAIL_SENDER`, `EMAIL_LINK_MINUTES` | Sign in by an emailed one-time link (T3-10). **Off, and no email provider is wired in.** `EMAIL_SENDER` names a registered sender (`web/email_senders.py`); the settings check refuses `EMAIL_LOGIN_ENABLED=true` without one in any environment, and in production refuses a sender that is for development only, which today means always. See "Sign-in, sessions and CSRF" |
| `FEATURE_WORD_SOURCE` | Off by default. Reads a `.docx` from the file itself with pandoc in the sandbox, in place of a LibreOffice PDF; the PDF route stays the fallback for what the reader does not take. See "Word files read from the file" |
| `FEATURE_COURSE_GRANTS` | Off by default; needs `FEATURE_NOTATION_MEMORY`. Course grants (WS27.1, `web/shares.py`, `routes/courses.py`): the owner of a course gives a person, by the address they sign in with, the right to `view` or `review` every document in it, now and later. Off, the People section is not there, `/courses/{id}/people...` answer 404, and a `course_grants` row that exists gives no right. See "Course grants" below and docs/deploy-railway.md, "Before `FEATURE_COURSE_GRANTS` is turned on" |
| `FEATURE_CLASS_LINK` | Off by default. The class link (WS27.2, `web/links.py`, `routes/class_link.py`): the owner of a ready document makes one link that opens the published student version at `/s/{token}` without a sign-in, until a last day at most 180 days away. Off, there is no section on the share page and `/s/...` answers 404. See "The class link" below and docs/deploy-railway.md, "Before `FEATURE_CLASS_LINK` is turned on" |
| `OFFICE_INPUT_ENABLED`, `SOFFICE_PATH`, `OFFICE_TIMEOUT_S` | Word and PowerPoint uploads (T3-30). On by default but taken only where LibreOffice is installed (`SOFFICE_PATH`, else `soffice` on `PATH`); `OFFICE_TIMEOUT_S` (90) is how long LibreOffice may take for one file. See "Uploads and limits" |
| `FEATURE_TABLES`, `FEATURE_LONG_DESCRIPTIONS`, `FEATURE_NOTATION_MEMORY` | Content features, all off by default in code; which are on in production is in the production profile |
| `EQUATION_FILE_FACTS` | Equation reading flag (docs/steps.md), off by default in code; production's value is in the production profile. Turning it on needs a `PIPELINE_VERSION` bump. The line context, the glyph checks, the corrections from the glyphs and the model's page order have no switch: they always run. Layout reads every page one way (docs/layout.md): it has no switches |
| `TABLE_FILE_FACTS`, `FIGURE_LABELS_ALWAYS` | What the file knows goes with the table and the figure (docs/steps.md, docs/tables.md, docs/layout.md), all off by default in code and in the production profile. Each one that is turned on needs a `PIPELINE_VERSION` bump: `TABLE_FILE_FACTS` and `FIGURE_LABELS_ALWAYS` change the request of their step (and its prompt). `TABLE_FILE_FACTS` on also sends the words printed in each table, so the tables row of `web/recipients.py` (the privacy page) must say so, with a new `stated` day, in the same release |
| `FEEDBACK_QUESTIONS_ENABLED`, `EVENTS_ENABLED` | The two questions after a download, and content-free usage events (`events` table; see "Usage events"). Both on by default; the questions are stored as events, so they need both |
| `ANALYTICS_ENABLED` | Product analytics (see "Product analytics"): PostHog loaded and sent through this app's own `/m/` proxy, page views plus a few named funnel events. **Off by default**: the privacy notice's "Cookies" section says there are no analytics. Production refuses to start with it on until the notice (`web/templates/privacy.html`) names PostHog and no longer says "no analytics" (`ops.launch.analytics_notice_problem`; `launch-check` lists the same). The notice has no version number, so the check reads its text |
| `FEEDBACK_URL` | Where the footer's "Send feedback" link goes (http or https only). Unset: an email to `CONTACT_EMAIL`. A form service here is a new data processor: name it in the privacy notice first |
| `BASE_URL` | Builds the OAuth redirect URIs, `${BASE_URL}/auth/callback` (Google) and `${BASE_URL}/auth/microsoft/callback` (Microsoft). Production: `https://readablestem.com`, so Google's redirect URI is `https://readablestem.com/auth/callback` |
| `SIGNUP_MODE` | `allowlist` (the default: only people an admin added may sign in) or `open` (anyone with a verified Google identity, or an allowed Microsoft one, gets an account at the first sign-in). See "Sign-up modes and access tiers" |
| `OPEN_TIER_DAILY_PAGE_QUOTA` (150), `OPEN_TIER_DAILY_REREADS` (30) | What an open-tier account may do per UTC day: pages to convert, and model reads from the review screen (a region marked as an equation, a table cell read as math). Invited accounts keep `PER_USER_DAILY_PAGE_QUOTA` and have no read allowance beyond the rate limits |
| `MAX_NEW_ACCOUNTS_PER_DAY` (100) | Accounts open sign-up may make per UTC day, for the whole service (`signup_days`). 0 pauses sign-up |
| `OPEN_TIER_DAILY_SPEND_CAP_USD` (4.00) | The pool of the day's model spend that open-tier accounts' documents share. It sits inside `DAILY_SPEND_CAP_USD`, not on top of it. 0 closes it |
| `ADMIN_EMAILS` | Comma-separated; made allowed admins at every start-up |
| `DEV_LOGIN_ENABLED` | Enables `/dev-login` (only with `ENV=dev` or `test`) |
| `DAILY_SPEND_CAP_USD` | Global model spend per UTC day (`spend_days`) |
| `PER_USER_DAILY_PAGE_QUOTA` | Pages per invited user per UTC day (`quota_days`); open-tier accounts have `OPEN_TIER_DAILY_PAGE_QUOTA` instead |
| `STORAGE_PER_USER_MB` (300), `STORAGE_OPEN_TIER_MB` (250), `STORAGE_GLOBAL_MAX_MB` (2000) | Stored-bytes caps (`web/storage.py`, docs/operations.md "How much the uploads weigh"): per person by tier, counted with the quota checks in the job's own transaction, and for the database as a whole, 40% of its volume (over it, uploads get a 503 until the purge has caught up) |
| `MAX_UPLOAD_MB` (50), `MAX_PAGES_PER_JOB` (100), `MAX_CONCURRENT_UPLOADS` (3) | Upload limits (the last: uploads taken in at once per instance, one per user) |
| `MAX_LARGE_UPLOAD_MB` (100), `MAX_SOURCE_PAGES` (500) | A file over the limits above, up to these, is kept so its pages can be chosen and converted in parts ("Large files in parts"); `MAX_LARGE_UPLOAD_MB` is also the most one upload request may carry, files together (the old 30 was sized for Cloud Run's 32 MiB request limit, which a Cloud Run deployment still has; Railway documents none). Equal to the limits above, they turn the feature off: such files are refused |
| `FEATURE_LATEX_SOURCE` | Takes `.tex` files and zips of a LaTeX project ("LaTeX source" below, ADR 0008). Off by default (production's value: the production profile; the start-up sandbox probe passes on Railway with the Landlock backend); needs the image built with `INSTALL_LATEXML` and a PASS from `readablestem ops sandbox-probe` |
| `FEATURE_BEAMER_SOURCE` | Takes Beamer decks within LaTeX source ("LaTeX source" below). Off by default (production's value: the production profile); off, a Beamer deck is taken as a PDF and its source gets "cannot convert from source yet"; needs `FEATURE_LATEX_SOURCE` |
| `FEATURE_BATCH_ZIP` | Takes a `.zip` of documents as a batch ("Zip of documents and the batch page" below). Off by default (production's value: the production profile) |
| `MAX_USD_PER_JOB` ($6.00), `MAX_MODEL_CALLS_PER_JOB` (1200) | Per-job budget given to the model client (all attempts together). |
| `MAX_USD_PER_PAGE`, `MAX_MODEL_CALLS_PER_PAGE` | Lower the per-job caps for short documents: a job may use at most this much per page of its upload (code defaults $0.30 and 80; with `MODEL_PROVIDER=anthropic`, as in production, the dollar default is $1.00), so one dense page cannot use a long document's allowance |
| `FEATURE_IMAGE_PAGES`, `IMAGE_PAGES_MODEL`, `IMAGE_PAGES_USD_PER_PAGE` ($0.25), `IMAGE_PAGES_MAX_USD_PER_JOB` ($7.50), `ANTHROPIC_EFFORT_IMAGE_PAGES`, `IMAGE_PAGES_TIMEOUT_S`, `IMAGE_PAGES_DPI`, `IMAGE_PAGES_OMISSION_CHECK` (default on), `IMAGE_PAGES_RECOVER_OMISSIONS` (default on), `IMAGE_PAGES_VECTOR_CHECKS` (default on: a letter in the other case, a power lost, added or moved, and ink no block accounts for are flagged by comparing the reading with the strokes, docs/layout.md) | Scanned and handwritten pages read from an image of the page (ADR 0007, "Scanned and handwritten pages on request" below); the omission check makes writing the reading left out a required decision, and the recovery reads such a stretch from a picture of just that part so it is converted instead; a second reading of each `medium` block with a formula from a picture of its line was tried and removed (docs/eval-handwriting.md, "Root causes and fixes"). The flag only offers the upload option; the model is the main one unless `IMAGE_PAGES_MODEL` says otherwise; a job that asked may spend `IMAGE_PAGES_USD_PER_PAGE` a page, at most `IMAGE_PAGES_MAX_USD_PER_JOB`, when that is more than `MAX_USD_PER_JOB` and `MAX_USD_PER_PAGE` allow |
| `MODEL_PROVIDER`, `OPENAI_API_KEY`, `MAIN_MODEL`, `CHEAP_MODEL` | Which provider answers (`openai` is the default in code; production's provider is in the production profile) and its key and models |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MAIN_MODEL`, `ANTHROPIC_CHEAP_MODEL`, `ANTHROPIC_WORKSPACE_ID`, `ANTHROPIC_EFFORT_MAIN`, `ANTHROPIC_EFFORT_CHEAP`, `ANTHROPIC_REFUSAL_FALLBACK` | With `MODEL_PROVIDER=anthropic`: the key (required in production instead of `OPENAI_API_KEY`), the models per role (defaults in `config.py`), the workspace id an organization-level key needs, how hard the models think, and the server-side refusal fallback. `MAIN_MODEL`/`CHEAP_MODEL` are then not used. docs/deploy.md, "Using Claude" |
| `FAKE_MODELS` | Dev and test only: every model request is answered by the offline client (placeholder output), so the app runs end to end without an OpenAI key. Refused in production |
| `MODEL_ANSWERS_FILE`, `MODEL_ANSWERS_OFFLINE`, `MODEL_ANSWERS_REKEY`, `MODEL_ANSWERS_LIVE_USD` | Dev and test only: the real client sits behind a JSON-lines file of recorded answers (`eval/answers.py`, the format `eval pipeline --answers` uses). `MODEL_ANSWERS_REKEY=true` reads a file recorded before 2026-11-11 through its older keys and writes each row found that way again under the new one (docs/eval.md, "Recorded answers"). A recorded request is answered from the file at no cost; any other is asked and appended, so a walkthrough or browser test pays for each answer once. With `MODEL_ANSWERS_OFFLINE=true` a missing answer is refused instead of asked, so a replay spends nothing. `MODEL_ANSWERS_LIVE_USD` is the most one process may pay for answers the file lacks: once that is spent a missing answer is refused in the same way, and replayed answers do not count. A replay also needs no room under `DAILY_SPEND_CAP_USD`: uploads and the worker are not held back by the headroom a live call needs (`web.spend.conversion_headroom_usd`), so a copy of the server with a $0.01 cap still converts. Conversions and review-screen re-reads are both recorded. Ignored with `FAKE_MODELS`; refused in production. Keep the file outside the repository |
| `RETENTION_HOURS`, `OPT_IN_RETENTION_DAYS` | When a job is deleted: 24 h after the last activity, 7 days if the user keeps it, 30 days from upload if they also let ReadableSTEM look at the results (`web/retention.py`) |
| `CRON_TOKEN` | Shared secret for `/internal/cron/aggregate-and-purge`, compared in constant time. Required in production, at least 32 characters, or the purge would never run; the route also guards the daily paid canaries. Every call counts against the cron rate limit, wrong tokens included |
| `RUN_WORKER`, `WORKER_POLL_S` | Run the worker thread in this process; queue poll interval (an upload or a new part wakes the worker at once, so this is only the wait between looks at an idle queue) |
| `SOURCE_URL`, `CONTACT_EMAIL` | Footer "Source code" link (the AGPL source offer; the license sentence is on /terms, ADR 0003 addendum); contact on the 403, privacy and terms pages |

## Routes

The routes themselves are the decorators in `web/routes/*.py` and `web/app.py`; that is the
list. This table says who may call the main ones and what they do. It leaves out routes
described in the section of their feature (sharing, courses, the class link, sign-in) and the
admin, SEO and file routes, so a route missing here is not a route that does not exist.
`tests/_routes.py` names the routes the tests answer. In the Who column, `owner`, `review` and `view` are what a document's routes need
(`routes.jobs.job_access`; "Sharing a document" below): the owner always has it, and a person
the owner shared the document with by email has it if their right is that one or a higher one
(`view` < `review` < `owner`). `signed in` routes are about the person's own account and lists.

| Method and path | Who | What |
|---|---|---|
| GET `/` | anyone | A headline, one line, "Hear the difference" (equation 2.4 of the demo twice: an equation-only crop of the PDF and the live MathML, each with what a screen reader says and a Play button), "How accurate it is" (`_proof_chart.html` with `compact=true`: the two `headline` rows of `proof_facts.chart`, what a listener hears and the wrong equations nobody is asked about, for ReadableSTEM, the Opus chatbot and the Haiku chatbot on the newest registered held-out test, bars drawn from `data/realworld/results-fresh5.json` through `web/proof_facts.py`, with a real table behind them, one line of words with the sample, and one link, "All results and other tools", to the comparison guide), three lines on what it handles (from the feature flags), and the questions folded (who can use it, what happens to documents, why now, offices, who makes it). The review load, daily limits and the four measures with their methods are on `/limits`; the earlier chatbot-ahead result is history there, in `PROOF.md` and in the README, reached from the guide and `/limits`. The full chart (six measures, the first test's heading and figure counts and the evidence link) is on the comparison guide and the offices page |
| GET `/demo/source.pdf` | anyone | Page 3 of the demo's source PDF, linked from the landing page (`web/demo/source.pdf`) |
| GET `/style` | dev/test only | The tokens and components on one page for the screenshot and axe checks; 404 in production (`web/dev_only.py`) |
| GET `/demo` | anyone | `web/demo/index.html` if present (served with the sandbox CSP, an `ETag` and `Cache-Control: public, max-age=3600`, and a 304 for a matching `If-None-Match`: "Security headers"), else a "being prepared" page |
| GET `/demo/listen` | anyone | "Listen as a student" for the stored demo: the transcript of what a screen reader roughly says, with the player ("Listen as a student", below); `noindex`, read-only |
| GET `/guides` | anyone | The list of the guides below it, each with an audience line, its summary and date (`seo.GUIDES`); in the sitemap, `llms.txt` and the footer. The comparison guide ("Choosing a tool for STEM course files") opens with a short decision list by file and need, then the table; its Inputs cell and the landing, limits, ADA, offices and privacy pages name LaTeX source only when `latex_source` is on |
| GET `/privacy`, `/terms` | anyone | Each opens with a short summary (privacy: a retention table, `_retention_table.html`, the default and every exception, from the settings; terms: "In short"). The beta wording, describing the real behavior (hourly purge, the `backup` service's daily database dumps kept about 6 days). `readablestem ops launch-check` lists any unfinished wording left on the public pages |
| GET `/privacy/retention` | anyone | The retention summary, a one-page HTML download for an office (`retention_summary.html`): what is kept, for how long, who receives it and the deletion rules, from the same settings, data list (`offices.data_items`), recipients and `_deletion_rules.html` as `/privacy` and `/security`. Linked from `/privacy` and `/security` |
| GET `/for-accessibility-offices` | anyone | The page for an accessibility or procurement office (`web/offices.py`, `offices.html`): data flow (an SVG with a described list as its text equivalent), a table by kind of data (what is sent where and for how long) at the top, written from `offices.data_items`, a pointer to the table by company on `/security#by-company` (one row per entry of `web/recipients.py`, the list `/privacy` uses), retention from the settings (`_retention_table.html`), no training and the `store` setting (OpenAI path only), student records (FERPA), what the tool does not do, an eight-step pilot checklist. It makes no conformance claim (`tests/test_web_offices.py`). Linked from every footer, in the sitemap and `llms.txt` |
| GET `/for-accessibility-offices/summary` | anyone | The same facts on one printable page, a self-contained HTML file sent as a download (`offices_summary.html`, inline style, no script, `VIEW_CSP`); not indexed. Its table of data is the page's (`offices.data_items`), the pilot is an ordered list, and it prints on one Letter or A4 page (`tests/test_web_ux2_lane_d_browser.py`) |
| GET `/limits` | anyone | Known limits: what you can upload first (file types, size, daily limits, storage, how long it is kept), then what it handles and does not do, how much review it needs, and the measured accuracy (including tables, links, color, language and file types, as this server is set up) |
| GET `/help` | anyone | The help pages and what each one answers (WS25.4, F-384): how to review, posting, when a LaTeX upload fails, and the known limits page (linked, not repeated). The list is `templates/_help_pages.html`, which every help page ends with as a row of links; a "Help" link is in the footers (not the sign-in pages' one-task footer) |
| GET `/help/review` | anyone | "Reviewing a converted document": the kinds of item, what each button does in the screen's own words, the keyboard shortcuts and their switch, accepting many at once, the page tools, what happens to a decision left open, and how to tell a document is ready to post. Linked from the review screen and the list view |
| GET `/help/latex` | anyone | "When a LaTeX upload fails": what a `.tex` file or zip may hold, each upload and stop message and what to change, and the classes and packages that are not read. Reads the limits and the refused lists the upload checks use; with LaTeX source off it says so. Linked from the LaTeX line of the upload form, from a refused LaTeX upload and from a stopped LaTeX job |
| GET `/help/posting` | anyone | "Posting the file in your course": upload it to Canvas Files and link it, never paste it into a page; make the HTML the main version and keep the PDF only as a labeled print copy (28 CFR 35.202, the DOJ fact sheet); check with your accessibility office; guidance, not legal advice |
| GET `/pricing` | anyone | Free during the beta, the limits that apply (`_upload_limits.html`, shared with `/limits`), no prices, and that pricing for offices is not set |
| GET `/security` | anyone | What is stored and who receives it (the data matrix, then the same data by company, `recipients-table`), how long it is kept, sign-in and who can see a document, how uploaded files are handled, what has and has not been tested, that no data agreement is offered, how to report a problem. Everything depends on the settings (`offices.offices_context`) |
| GET `/favicon.ico`, `/apple-touch-icon.png`, `/site.webmanifest` | anyone | The icons browsers and phones ask for at the root (the files in `static/`, served by `fixed_file`) and the web app manifest (name, start URL `/`, `display: minimal-ui`, the 192 and 512 px icons, theme and background color from `--bg` in `tokens.css`; `base.html` links it and gives the light and dark `theme-color`). Every icon, and the social card, is drawn from `static/icon.svg` by `scripts/brand_icons.py` (`favicon.ico` at 16, 32 and 48 px, the 192 and 512 px icons, the 180 px touch icon on the page background, and `social-card.png` in Source Sans 3); `base.html` links the SVG first and the `.ico` as the fallback; the SVG icon is served from `/static/`, so the static-file rules apply to it |
| GET `/status` | anyone | Service status: up, conversions open or paused for today, whether the AI service is answering (from this server's own last requests), documents waiting and converting (numbers only; 503 when the database does not answer). It says when it was checked (a local-time `<time>`), links to itself as "Check again", and says that the AI service line is the last 10 minutes of this server's own requests: with none it reads "No recent requests; availability untested", with some "Recent requests were answered" and their number and last time (`provider_health.observed`). `?refresh=1` reloads the page every minute (a `<meta http-equiv="refresh">`, off unless asked for, with a link to stop it) |
| GET `/login` | anyone | Sign-in page; when sign-up is open, the consent ("signing in makes an account", terms and privacy notice) is plain text under the buttons. Sign-in pages use the short footer (`footer_mode = "minimal"`, read by `base.html` and `_footer.html`) |
| POST `/login` | anyone | Redirects to Google (CSRF-checked form) |
| GET `/auth/callback` | Google | Finishes sign-in; with open sign-up a new verified address gets an account (303 to `/app`); 403 page if not allowlisted (allowlist mode), blocked (open mode) or email not verified; 503 "Sign-ups are full for today" when the day's new accounts are used up; 429 when one address has made too many accounts |
| POST `/login/email`, GET and POST `/login/email/confirm` | anyone | The emailed sign-in link (404 unless `EMAIL_LOGIN_ENABLED`): the form answers with the same page for every address; the link opens a page with a button, and only the button's POST (CSRF-checked) uses the link up. See "Sign-in, sessions and CSRF" |
| POST `/login/microsoft` | anyone | Redirects to Microsoft (CSRF-checked form); 503 when Microsoft sign-in is not set up |
| GET `/auth/microsoft/callback` | Microsoft | Finishes sign-in (with open sign-up, makes the account of an allowed tenant's new address, as for Google); 403 page if the organization is not set up for the beta or the person is not allowlisted or is blocked, 400 for any token that fails a check. With `admin_consent` (an IT admin back from the approval link, deploy.md step 3b): a thank-you notice on `/login`, nothing else |
| GET, POST `/dev-login` | dev/test only | Any email, no password; the mode and the allowlist still apply |
| POST `/account/keep-default` | signed in | "Keep new documents for 7 days by default" (CSRF-checked): sets whether the upload form's 7-day box starts checked; changes no document already uploaded |
| GET `/account` | signed in | The address and name held, the access tier, today's limits, and the "Delete my account" link ("Sign-up modes and access tiers") |
| GET, POST `/account/delete` | signed in | "Delete your account?" confirmation; only a POST with `confirm=yes` (and the CSRF token) erases the account and everything of theirs, signs them out and goes to `/` |
| POST `/logout` | signed in | Clears the session |
| GET `/app?revises=` | signed in | My documents as a to-do list (below; the revised-version link is on the document's own page), then the upload form; with `revises=<job id>` of the person's own finished document, the form for a revised version of it ("Revised versions" below) |
| GET `/app/documents?v=&course=` | signed in | The documents list alone, polled by htmx while a document is waiting or converting (204 while unchanged); with `course=` only that course's documents (the course page polls it) |
| POST `/jobs` | signed in | Upload of one file or up to 30 (10 for an account made by open sign-up), or a zip of documents: checks, quota, queue, one job each; 303 to `/jobs/{id}` for one file, to `/uploads/{id}` when it is kept for choosing its pages, 303 to `/app/batch/{id}` (the batch page) for several or for a zip of documents ("Uploads and limits") |
| GET `/app/batch/{id}` | owner | The batch page: each document of one upload with its status now, a live summary line, the large files waiting for their pages and the files not uploaded; polled by htmx while anything is unfinished (204 while unchanged); 404 for anyone else's, a stale and a malformed id ("Zip of documents and the batch page") |
| GET `/app/batch/{id}/download` | owner | One zip of that batch's documents that are ready to post (finished, no decision open); 409 when none is; 404 as above |
| GET `/app/upload/{id}` | owner | The old address of the answer to an upload of several files: 303 to `/app/batch/{id}` for the owner, 404 for anyone else |
| GET `/app/download` | signed in | One zip of the person's ready documents ("Several files, courses and download all"); `?format=docx` or `?format=epub` makes the zip of Word or EPUB files (400 for any other value, 503 for Word without pandoc) |
| POST `/sample` | signed in | Opens the person's sample document, made from the recorded conversion; 303 to its job page ("The sample document") |
| GET `/uploads/{id}` | owner | A large file kept for choosing its pages: two page fields with "Add part" (`static/parts.js`), the parts as a list with their page counts, the typed box under "Type the pages instead", "Shrink large pictures first" ("Large files in parts") |
| GET `/uploads/{id}/preview?parts=` | owner | The parts list and its summary line for the text typed so far (an htmx fragment, nothing stored; 404 for anyone else's) |
| POST `/uploads/{id}` | owner | Convert the chosen parts: each is cut out, checked, counted against the quota and queued as a document of its own; rate limited like an upload. 400 for pages that cannot be used, 413 for a part over the size limit, 429 for the quota or the caps |
| POST `/uploads/{id}/delete` | owner | "Discard this file": only a POST with `confirm=yes` deletes it, any other POST shows the confirmation page |
| GET `/jobs/{id}` | view | The job page: status, live progress, what is left to do, the before/after card, notices, results, language (below) |
| GET `/jobs/{id}/status?v=` | view | Status fragment for htmx polling (204 while unchanged); changes per step. When the job has finished it answers with the status box plus the heading and `#job-body` out of band, so the open page becomes the finished page without a reload. Opened directly (no `HX-Request` header) it redirects (303) to the job page: a fragment is never a page (`web/poll.py`) |
| GET `/jobs/{id}/progress?v=` | view | The list of steps with their counts, polled on its own outside the live region (204 while unchanged); the same redirect when opened directly. A step with counts draws a `<progress>` element with its text beside it |
| POST `/jobs/{id}/cancel` | owner | "Cancel" on a waiting or converting document (WS11.3a). A queued job stops at once (`canceled`) and its pages come back when they were counted today; a running one is asked to stop and the worker ends it at its next reservation or beat with nothing returned. The upload is kept; "Convert it" (the retry route) starts it again without using a try. A finished document that was being converted again is finished again, with the file it had |
| GET `/jobs/{id}/draft?format=&course=` | review | Asked before a draft leaves (SW21, `web/output.py`): what students would get, the banner the file will open with, "Review N decisions first" or "Download the draft anyway" for the file type asked for (`html`, `canvas`, `cartridge`, `docx`, `epub`); with none open, 303 to the finish line; 403 for a person who can only view |
| POST `/jobs/{id}/draft` | review | "Download the draft anyway": makes the confirm token (signed with the session's secret, for this job and its current `output_version`, 10 minutes) and 303s to the download with it. Every single download of a draft without a valid token 303s to the GET above, so a typed or bookmarked address cannot skip the question; with the token the file's name ends in `-draft`, its head carries `<meta name="readablestem-state" content="draft">` and its `main` opens with "Draft: N decisions are still open. Not for students." (after the skip link, so a reader moving by landmark finds it) (in the Word, EPUB, Canvas and Cartridge files too). A person who can only view gets a 403 from every download of a draft; the student preview (`/view`) of a draft carries the same banner |
| POST `/jobs/{id}/language` | owner | Confirm or change the document language (`lang`, one the control offers); lang_source becomes "user" and the HTML is made again |
| POST `/jobs/{id}/title`, `/jobs/{id}/contact` | owner | Change the document's title or its contact line (CSRF-checked, not rate limited; the HTML is made again) |
| POST `/jobs/{id}/keep` | owner | "Keep for 7 days": the deletion time becomes seven days from now; 429 and nothing changed when it would put the person over the 40 kept documents |
| POST `/jobs/{id}/retry` | owner | "Try again" / "Convert the missing items" on a stopped or partly converted document (below): the same job goes back in the queue; 409 when it is not stopped or has had its 3 tries, 429 with 10 documents already waiting or converting; rate limited per address and per person |
| GET `/jobs/{id}/download` | view | The HTML as an attachment |
| GET `/jobs/{id}/combine` | owner | One HTML file from the finished parts of this document's source that the person still keeps, in page order ("Combining the parts of a long source" in docs/output.md). A GET like "Download all" (no token; each part in the file restarts its deletion clock and counts as downloaded; a part with a decision open is held back; `?format=docx` or `?format=epub` gives the joined file as Word or EPUB, recorded in that file type); with fewer than two such parts it answers 200 with the combine page below instead of a file; 404 for another person's or an expired document |
| GET `/jobs/{id}/combine/parts` | owner | The combine page (`templates/combine.html`, `views.combine_view`): always 200 for a part of a file converted in parts. A row per part the person keeps, in page order, with its state as the list words it (`web/states.py`), the open decisions and a Review link to the first open one (the review screen's own queue), then "Combine the N ready parts (leaves out M)" with the Word and EPUB links, or what is still needed when fewer than two are ready. Linked from every part's page (`_job_parts.html`); 404 for another person's, expired or non-part document |
| GET `/jobs/{id}/download/canvas` | view | The Canvas export as a zip (`pipeline/export_canvas.py`, docs/output.md "The Canvas export"): `index.html` with no style block, `images/`, `README.txt`, and with `?course=<digits>` (the Canvas course number) `canvas-page.html` to paste into a Canvas Page. A bad course number is a 400 page; a job that is not done is 409, another user's or an expired one 404. Recorded as a download. The job page's "For Canvas (zip with images)" is a plain GET form (no script, no token: like the HTML download) |
| GET `/jobs/{id}/download/cartridge` | view | The same page as an IMS Common Cartridge 1.3 package, `.imscc` (`pipeline/export_cartridge.py`, docs/output.md "The Common Cartridge export"). Same errors and recording as the Canvas zip; a plain link on the job page |
| GET `/jobs/{id}/download.docx` | view | The document as a Word file with native equations (`pipeline/export_docx.py`, docs/output.md "The Word export"). The same rules as `/download`: another user's or an expired job is 404, one that is not done 409, the file is made again first when a review write left it out of date, the deletion clock restarts, and it is recorded as a download (code `open` when decisions were still open) with the file type `docx`. The file is built once per version of the document and kept (`web/export_store.py`, a `blobs` row of kind `export`, deleted with the job): a repeat download is answered from it and still restarts the clock and is recorded. 503 when pandoc is not installed or two Word files are already being made; 409 with a plain page when the file cannot be made (the HTML stays available). A plain link in the Word route of "Where will you post it?" on the finish line, shown only when pandoc is installed |
| GET `/jobs/{id}/download.epub` | view | The document as an EPUB 3 publication (`pipeline/export_epub.py`). Same rules, errors and recording as the Word file (file type `epub`); a plain link in the EPUB route of "Where will you post it?" |
| GET `/jobs/{id}/share` | owner | Who can open this document (G1, "Sharing a document" below): the people and their right, the form to add one, the document's address to copy. 404 for a sample or an unfinished document |
| POST `/jobs/{id}/share` | owner | Give a person (`email`, in full) the right `role` (`view` or `review`), or change theirs; 422 with the reason beside the field for an address that is not one, your own, a right that does not exist, or an eleventh person. CSRF-checked, nothing is sent |
| POST `/jobs/{id}/share/{share_id}/revoke` | owner | Without `confirm=yes` the answer is the question "Remove <address> from <title>?" (`share_remove_confirm.html`; no address is in a URL, and nothing is written); with it, remove the person's access, effective on their next request. A second click on a person already gone gets the same notice as the first. CSRF-checked, one-submit form `share.revoke` |
| GET `/jobs/{id}/view` | view | The HTML inline, sandboxed (see below) |
| GET `/jobs/{id}/listen` | view | "Listen as a student": the transcript of what a screen reader roughly says for the converted file, with an optional player ("Listen as a student", below); 409 until the job is done; no POST |
| GET `/jobs/{id}/crops/{element_id}.png` | view | Original image of one equation, figure or table |
| GET `/jobs/{id}/review?item=&page=&accepted=1&cell=&note=&tools=1&change=` | review | Review screen: one decision at a time beside its page (below); `cell` (`r1c2`) opens that cell's form on a table; `note` (`link_text_unclear:p3-e4`) opens the panel of a notice about text (T3-7); `tools=1` opens the page tools and `change=<element>` the text open in them (T3-5, T3-16); `mode=page` (with `page=`) is "Fix something on a page" (WS19.6): the page's tools are the first panel under the heading "Page N", no decision is shown above them, and the optional items of that page follow; `add`, `left`, `top`, `right`, `bottom` describe a region to add |
| GET `/jobs/{id}/review/list?kind=&page=&part=&at=` | review | "All items as a list": every fix, grouped by kind, 25 cards a view; `kind` (`equations`, `figures`, ...) and `page` (1-based) narrow "Needs your decision" ("Review at scale" below); `part` (1-based) picks the view and `at` (an item, heading group or section id) picks the view that holds it |
| GET `/jobs/{id}/accept/{equations\|figures}?view=` | owner | The list of what "Accept equations that passed every check" or "Accept figures with generated alt text" would accept, its count, one page of it (`?page=`, 20 items) and the form that does it; with nothing to accept it says why and names the next step (the first of that kind still waiting, else the next decision) (404 for another kind) |
| POST `/jobs/{id}/accept/{equations\|figures}` | owner | Accept every item of the page the list shows (`ids`; with none, every candidate), as one write (CSRF, review `version` checked: 409 and nothing accepted when the document changed since the list was drawn); one Undo takes them all back |
| GET `/jobs/{id}/symbols?view=` | review | The Symbols screen of a document with handwritten equations: every symbol read in them, grouped with the ones that look alike, with counts and places ("Symbols in handwritten equations" below) |
| POST `/jobs/{id}/symbols` | review | Write one symbol as another of its family in every handwritten equation still waiting, except the places the form checked; one write (CSRF, review `version` checked: 409 and nothing changed when the document changed since the page was drawn; 422 when no symbol, or one outside the family, is chosen); one Undo takes it back |
| GET `/jobs/{id}/review/marks.css?page=N` | review | Where each mark and its frame go on page `N` (1-based; 404 when there is no such page), and the compare sizes of the equations on it (element ids and numbers only). `Cache-Control: private, no-cache` with an `ETag` made from what the page's marks are made of (see "Marks stylesheet" below): a repeat request that names it gets a 304 with no body, after the same access checks as the screen. With `v=<tag>`, the screen's own link, `private, max-age=31536000, immutable` while the tag is the page's current one |
| GET `/jobs/{id}/pages/{n}.png` | review | Page `n` (1-based) of the upload, rendered at 144 dpi and kept only in the web process's memory (`PAGE_IMAGE_CACHE_MB`, default 32; emptied with the job), `no-store` for the browser; 429 beyond four renders in progress for one person (a review page asks for the page and up to three crops of a repeated-heading group at once), 503 when the instance's two render slots stay busy |
| GET `/jobs/{id}/regions/{element_id}.png` | review | An item with the page around it: an equation with the words on each side (its differing symbol outlined), a heading with the whole lines around it (outlined), a figure, a table (outlined, its caption above it in whole); 429 and 503 as for pages |
| POST `/jobs/{id}/review/{element_id}` | review | Accept, save edit or reject one fix (a table's edit says what it changes: `change` is `cell`, `headers`, `use_local` or `not_a_table`; `action=add_data_table` adds a chart's data table read from the image; `action=describe` with `description` gives an item kept as an image its alt text, T3-16; `action=reread` reads a waiting equation's own picture again on the main model and replaces its proposal (WS8.5; rate limited as `reread`, one write that Undo puts back whole, an empty read leaves the day's count as it was and says so); `action=not_equation` gives a waiting equation's glyphs back to the text, a paragraph where it stands or the words back in their line (WS4.5; the same function, `pipeline/not_equation.py` `to_text`, the pipeline calls for the main model's verdict, so a box that verdict covers never waits; refused for a table's cell or an equation with no text from the PDF, recorded as `removed`, Undo puts the element, paragraph and fix back, and a revised file gets the same choice for the same picture and words, `carry_edits`)); a kind (`equations`, ...) in place of the id, the bulk accept removed on 2026-10-09, is a 404; with a heading group's key (`hg-p1-e7`), one decision for every heading of the group still waiting (with `scope=all`, for every heading of the group: a decided group decided again). A hidden `view` field (`split` or `list`) says which view to go back to, and `version` the review version the page was drawn at (a form from an out-of-date page is refused with a 409; "Stale tabs" below) |
| POST `/jobs/{id}/review/{element_id}/check` | review | The checks Save edit would run, on the LaTeX being typed (htmx, after a 0.6 s pause): an HTML fragment, nothing stored; 204 when signed out |
| POST `/jobs/{id}/undo` | review | Undo the job's last review write, from the page that write drew (its `version` must be the job's); a structural edit below is put back too |
| POST `/jobs/{id}/edit/{element_id}` | review | Change what the tool did not propose (T3-5): `action=text` changes the words of a paragraph, list item or heading (`text`), `action=heading` makes a paragraph a heading (`level`). Review `version` checked; 422 with the error beside the field |
| GET `/jobs/{id}/pages/{n}/region.png?left=&top=&right=&bottom=` | review | The region of page `n` the four edges (percent of the page) describe, cut as it would be added; rendered in the render child, kept in the same memory cache, never stored on disk; 404 for a region that is not one |
| POST `/jobs/{id}/pages/{n}/add` | review | Add a picture the tool did not find (`kind=picture`, `alt`) or mark a region as an equation (`kind=equation`: the equation step reads it, the answer is a required decision), the region as `left`, `top`, `right`, `bottom`. Rate limited (`edit_region`, and `reread` for an equation), one read at a time per person, under the job's and the day's spend caps |
| POST `/jobs/{id}/pages/{n}/omit`, `/restore` | review | Leave page `n` out of review and of the student file (T3-16), and put it back. From a kept-image card the form also sends `after=review` (and `view`): the reviewer then goes on to the next decision instead of the page tools |
| POST `/jobs/{id}/tables/accept-clean` | review | Accept every table that waits with nothing wrong found in it (T3-11), one write |
| POST `/jobs/{id}/tables/{element_id}/read-cell` | review | Read a table's math cell with the equation step and check it like a typed edit (T3-11); rate limited (`reread`), one read at a time, spend capped |
| GET, POST `/jobs/{id}/delete` | owner | A "Delete “<title>”?" confirmation page (the file, its upload time, the decisions made on it; the button is named `Delete “<title>”`, cut at 48 characters, and "No, keep it" is a button of the same size); only a POST with `confirm=yes` from that page deletes the job and everything made from it (WCAG 3.3.4, works without JavaScript). The list's Delete links open it with `?from=app`, so "No, keep it" goes back to the list. The account, course and upload-discard confirmations follow the same pattern (`page-confirm` body class, compact footer), and so do the questions for removing a person (a course's People section, the share page, the Admin page), a symbol and a class link: one heading that is the question, a short paragraph of what is lost, and two choices of the same size, the destructive button named for the thing and "No, keep it". `_delete_notes.html` ("Not reached by deleting": backups, what was already sent to the AI providers) is added to the pages that delete stored documents, files, a course or the account, since only those leave copies behind; removing access deletes nothing, so those pages do not carry it. The older delete pages and the newer ones are the one shape (WS24.6, O-108) |
| GET, POST `/jobs/{id}/feedback` | view | The two optional questions after a download, on a page of their own; POST stores them as usage events, once per document (404 when the questions are off) |
| GET, POST `/courses` | signed in | Courses (with `FEATURE_NOTATION_MEMORY` only, else 404): the user's courses; add one ("Courses and notation" below) |
| GET `/courses/{id}/download` | owner | One zip of the ready documents converted for the course ("Several files, courses and download all"); `?format=` as for `/app/download` |
| GET `/courses/{id}`; POST `/courses/{id}/rename`, `/courses/{id}/entries` | owner | A course's notation (an editable starter set of common bold vectors and matrices while it has none), its documents, rename and delete as separate sections; add a symbol |
| POST `/courses/{id}/starter` | owner | Add the checked starter rows as edited (`notation.add_starter`); nothing is added unchecked |
| POST `/courses/{id}/documents` | owner of the course and of each document | Put finished documents that are in no course into this course (`notation.attach_documents`): listed under it, their review screen and edit checks use its notation; they are not converted again (to read the PDF with the notation, upload it again for the course) |
| GET, POST `/courses/{id}/entries/{entry}`; GET, POST `.../delete` | owner | Edit or remove one symbol. "Remove" is a link to the GET question, which names the symbol, its meaning and note and says what is lost; its button posts. A repeated POST answers as the first did (`course.remove_entry`) |
| GET, POST `/courses/{id}/delete` | owner | "Delete <course>?" confirmation; only a POST with `confirm=yes` deletes |
| GET `/jobs/{id}/record`, `/jobs/{id}/record.csv` | view | The review record (T3-6, "The review record" below): a page to print and a CSV; anyone who may open the document (a person's address is shown to the owner only, and the CSV names who decided in the owner's file only), finished jobs only (409 otherwise), changes nothing |
| POST `/courses/{id}/suggestions` | owner of the course (and of the job, when sent) | Add the checked symbols found in the course's documents; back to the course page or the job page |
| POST `/courses/{id}/remember` | owner of the course and the job | "Remember for <course>" from the review screen; back to the review screen |
| POST `/courses/{id}/people` | owner of the course; setting on | Give a person (`email`, in full) the right `role` (`view` or `review`) on every document of the course, or change theirs (the share page's validation and words; at most 10 people per course); 422 with the reason beside the field. CSRF-checked, one-submit form `people.add`. 404 with `FEATURE_COURSE_GRANTS` off |
| POST `/courses/{id}/people/{grant_id}/remove` | owner of the course; setting on | Without `confirm=yes` the answer is the question "Remove <address> from <course>?" (so no address is in a URL); with it, remove the grant, effective on the person's next request. CSRF-checked, one-submit form `people.remove` |
| GET `/admin` | admins | Sign-up numbers (accounts today against the limit, accounts by tier, blocked), the allowlist with each person's tier, blocked accounts, today's spend against the cap and the open pool, the queue (how many stored documents are in each state, in the table's labels, F-213), aggregate counts, usage counts per day and per pseudonymous person |
| POST `/admin/allowlist`, `/admin/allowlist/remove` | admins | Add or remove someone (the Remove button's POST answers with a question that names the address and says what is lost, and removes only with `confirm=yes`, so no address is in a URL; adding makes them `invited`; removing blocks them). Every admin POST says what happened: "Nothing changed: ..." with the reason for an empty or unknown address or a repeat, never a success when no row changed (`routes/admin.py`, the words of `routes/sharing.SHARE_OUTCOME`'s shape) |
| POST `/admin/users/block`, `/admin/users/unblock` | admins | Block an account (the Block button and the "Block by email" form post, the answer is a question naming the address, and only `confirm=yes` blocks; signed out everywhere, jobs stopped, sign-ins refused in either mode, no new row) or lift the block (the tier is kept). Not oneself |
| POST `/admin/linked-emails`, `/admin/linked-emails/remove` | admins | Let an allowed instructor also sign in with another Google address, or take that away (T3-10; "Sign-in, sessions and CSRF") |
| POST `/internal/cron/aggregate-and-purge` | a scheduler (Cloud Scheduler on the Cloud Run path; production runs the `cron` service instead and does not call it) | `X-Cron-Token` header; aggregates, then purges, then runs the daily canaries |
| GET `/healthz` | anyone | `{"status": "ok"}` after a database ping, else 503 |
| GET `/healthz/ops` | anyone | `{"status": "ok"}`, or 503 `{"status": "stale"}`: the status word and nothing else. Stale means the daily backup (older than 26 h) or the hourly cron (older than 2 h) did not report to `ops_heartbeat` (`ops/heartbeat.py`), or the database holds `STORAGE_GLOBAL_MAX_MB` (`storage.database_bytes`) |
| GET `/admin/health` | admin | `{"status", "stale": ["backup"], "storage": {"stored_mb", "limit_mb", "full"}, "sandbox": {...}}` with the same status code: which tasks are late, the stored megabytes against the limit and the sandbox probe. The admin page shows the same |
| GET `/readyz` | anyone | `{"status": "ready", "checks": {"database", "worker", "model_provider"}}`, one word per check, 503 `not_ready` if any is not ok (docs/operations.md, "Health, readiness and shutdown") |

Every `/jobs/*` route answers 404 for a job that does not exist or belongs to someone
else, admins included, so job ids cannot be probed and admins never see documents. Its
owner, though, is told what happened to a document that is gone (UX review MF10): a job
past its `retain_until` (not purged yet) shows "This document has been deleted. It was
deleted automatically after 24 hours in
all" (the time the job was kept, whatever the choice; not "after upload", since the time
slides with the owner's work), and once the purge has removed the row, the owner's own
`uploaded` event still says the id was theirs, so the page says it was deleted. Both say
how long documents are kept now (24 hours, 7 days, 30 days from upload) and offer
"Upload the PDF again" (`/app#upload-heading`). Anyone else gets the plain "There is no
document at this address that this account can open" page, with the same help for every
case (check the address and the signed-in account, ask the sender; it may also have been
deleted), so a revoked share, an expired document and an id that never existed read the
same. It is a 404 either way. The
`/courses/*` routes do the same for courses.

**The page frame.** `base.html` draws the header and, through `_footer.html`, the footer. The
footer partial holds the one list of footer links (each target has one label) and three
arrangements: the full one for public pages, a compact one for signed-in pages and a short one
for the sign-in pages. The mark `aria-current="page"` in the main navigation and the footer
comes from the path alone: `deps.current_section` maps it to a section (`deps.SECTIONS`, the
longest matching prefix), so a document's pages (`/jobs/...`, `/uploads/...`, review, share,
Listen, record, draft) mark "My documents", `/courses...` Courses, `/account...` Account,
`/admin...` Admin, and a path in no section marks nothing. A route does not pass `active`; a new
page is added to `SECTIONS` when it belongs to a section the frame names.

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
  before. One multi-tenant app registration (deploy.md, step 3b) at the authority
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
- **Email sign-in link** (T3-10, `web/email_login.py`, `web/email_senders.py`, table
  `login_links`), behind `EMAIL_LOGIN_ENABLED` (off). Built so that turning it on needs one
  decision and one small module, not more code: Harish picks a provider and writes a class
  with `send(message)`, registered under a name and chosen with `EMAIL_SENDER`. Nothing is wired in; the start-up check refuses the setting without a
  sender, and in production without one marked `production_ok`. How it works: the same
  page is the answer for every address, so the form does not say who is on the list; a link
  is made only for an allowed person's own or linked address; the token is 32 random bytes
  of which only the SHA-256 is stored; a newer link replaces older ones; it works once and
  for `EMAIL_LINK_MINUTES` (15); opening it shows a button and the button's POST (with the
  session's CSRF token) signs in, so a mail scanner fetching the link does not use it up;
  redeeming is one conditional UPDATE, so two clicks sign in once; at most three messages
  per target address in 15 minutes whoever asks, besides the per-address sign-in limits; a
  failing sender is logged by type and never shown. The link is in the URL, so the host's
  request logs and the mailbox hold it until it expires or is used.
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
  token, and the server runs as before (the identity provider, the one-time sign-in link or
  the session answers a repeat). The live check of a typed value on the review screen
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
| Pages that differ | Invitation wording | Open wording (`signup_open` in the templates: login, landing, privacy, terms, limits, sign-in links, not-allowed, org-not-set-up) |

Open sign-up is for Google (verified email) and Microsoft (an allowed tenant; the token is
checked as always, and the address must be one the directory vouches for: the `email` claim with
`xms_edov` true, never `preferred_username`; it may make an account or link to an open-tier account
that is not an admin, and an invited person or an admin gets "Please sign in with Google" unless
their identity was linked before sign-up opened). The emailed sign-in link (off) never makes an account. Making an account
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
usage events, identities, linked addresses, sign-in links, daily counts, the row, and one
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
2. uploads in progress: at most `MAX_CONCURRENT_UPLOADS` (3) per instance and one per
   user (`uploads.UploadGate`). Each upload costs about three times its size in memory
   while it is read, copied and probed, so this keeps uploads to at most about 900 MB (three
   of the largest allowed, 100 MB each; near 100 MB for ordinary files) however many
   requests arrive at once (the limit was set for Cloud Run's `--concurrency=20`; it was near
   200 MB with 20 MB uploads, and the service now needs 2 GB: docs/deploy-railway.md, "Memory, CPU and request size"). Over the limit: a 503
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
   child process (`python -m readablestem.web.pdf_probe`) with a 30 s timeout. A crash or
   hang in MuPDF *while opening the file and counting pages* kills the child, not the
   server. Password-protected, unreadable or empty files and more than
   `MAX_PAGES_PER_JOB` pages are refused (422); a file that only opens after MuPDF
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
   probe's allowance of path items) never refuses the upload: the conversion keeps it as an image with
   a decision (docs/layout.md "Hidden text and page types"). The child caps its own address space at 768 MB. The conversion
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

With the flag on, the upload form has a checkbox, "Convert scanned or handwritten pages (slower;
every converted equation and table needs your check)", beside the exam box. It is the owner's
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
  (`outcome.image_pages_in`, the same count function) to its owner, with one button, "Read the pages kept as pictures" (`states.read_pages_step`,
  `POST /jobs/<id>/read-pages`, `retry.read_pages`, ux-instructor row 8): the same job, with the
  file it was uploaded with, goes back in the queue with the box checked, as "Convert it again"
  does. It counts none of the day's pages: pages are counted when a file is uploaded, and the file
  is not uploaded again (the rule "Try again" and "Convert it again" follow, `web.quota`). Its spend
  is bounded as a re-run's: the caps count from what the job had spent (`Job.cap_base_usd`), with
  the larger cap of a job that reads such pages, and the daily cap and open pool hold. The
  decisions made are kept (the job inherits from its own result), and once asked the job has the
  box checked, so the offer is gone. The same button, "Read the pages", is the next step of a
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
`OFFICE_TIMEOUT_S`. It makes a **tagged** PDF (`UseTaggedPDF`), so the headings and alt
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
with open changes is "Ready", never "Ready to post", with the sentence "Tracked changes ... Accept
or reject them in Word, then upload the file again"; `speaker_notes` (slides whose notes hold text),
`hidden_slides` and `comments` make *optional* notices (`office_speaker_notes`,
`office_hidden_slides`, `office_comments`, "Worth a look"), because the PDF export leaves each
of them out; `typed_equations` (OMML equations, Word and PowerPoint) is the job page's "How this
file was read" sentence (they are read as pictures of the PDF page, like any equation in a PDF);
`units` (slides, or the pages Word states) is built for a later charge and nothing reads it yet.
Counted and left out because no sentence needs them (rule 12): hidden runs, fields, text boxes,
headers and footers, footnotes, tables, pictures. The notices are added to the result when the
worker stores it (`web/office_census.py`), so "Try again" does not list them twice.

Not done: Word fields are not evaluated (an `INCLUDETEXT` field did not read the local file
it names, tested); no PowerPoint conversion could be run on the development box (Impress is
not installed there), so that path is covered by the file checks and a stand-in only.
`readablestem convert FILE.docx` takes Word and PowerPoint files too.

A third box, off by default and always in view under the file field (it changes what students
get, so it is not folded into a group): "Exam or quiz: describe figures without giving answers"
(`exam`). It is stored as `jobs.exam_mode` and the worker passes it to the conversion as
`ConversionOptions.exam_mode` (`web/notation.conversion_options`, which also carries the
course notation; with neither, the run uses the settings' flags as before). The options are in
force for every step of the run (`pipeline/options.py`), so each step that describes content can
read the fact. Figure descriptions say what is shown and never the result
(`pipeline/figure_step.py`); the page-image reader's figure descriptions do not read it yet (the
prompt `image_page.md` has no exam wording, and a changed prompt is a changed request).

The choice is said where the document is handled, in one set of words (`web/exam.py`, the Jinja
global `exam_words`): the job page ("Exam or quiz: figure descriptions do not give answers." or
"Not an exam or quiz: figures are described normally.", with "Change the exam or quiz choice" for
the owner of a finished document, which opens the revised-upload form with the box ready), a mark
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
polite region `#exam-hint` under the box ("A file name says “midterm”. Check the box above if
students will be tested with it."); it goes when the box is checked or the files change, and it
never checks the box or moves focus. The words and the sentence reach the script as data
attributes of the box. The server cannot see a file name before the upload, so without
JavaScript nothing changes there. After the conversion, the job page of a finished document that
was not converted as an exam, and whose title or file name holds one of the words, adds one line
(`_job_exam.html`, `#job-exam-hint`) with the word and, for the owner, the same "Change the exam
or quiz choice" link. It is computed from the title and file name when the page is rendered and
stored nowhere; it blocks nothing and changes no count, and no prompt reads it. The student's
page and files never say it.

**The form's shape** (`_upload_form.html`, ux2-lane-a): the file field with its facts, then two
groups that are one line each until opened, then "Upload and convert". The "Language of the document" select ("Detect it" by default; stored as `Job.language` and `PendingUpload.language`, and handed to the converter as `ConversionOptions.language`, which is not part of a step's key) and the exam box sit between the
file field and the groups. "How to convert it" (course and scanned and handwritten pages, each when
offered) and "How long to keep it" each say what
is set now ("No course · Scanned pages kept as pictures"; "Deleted 24
hours after you last work on it."); static/app.js rewrites that line as boxes change, and a group opens by itself when it
holds a choice that is not its default. The scan box says first what it is for: it reads a PDF
that is all scans or handwriting (without it such a PDF is held, and its page offers one button
that reads it: `routes/jobs._hold_only_images`), while a mixed PDF keeps its scanned pages
as pictures marked "Not converted" unless it is checked. "Main file of a zip" is offered only with
LaTeX source on, inside a disclosure. When an upload is refused, the form comes back before the
documents list with every choice kept (`routes/jobs.form_values`; only the file has to be chosen
again), the error summary takes focus, as on every form, and its link goes to the file chooser right
under it (to the scan box for a scan refusal, which is the step to take), and the message says
what is unavailable and offers the PDF route (LaTeX source on a server that cannot run it:
"Compile it to a PDF and choose that here instead").

Two separate boxes, both off by default (T1-8, `web/retention.py`): "Keep for 7 days"
(`keep`; deleted 7 days after the last activity) and "Also let ReadableSTEM look at the results (30 days)" (`share`; implies
keeping). They set `jobs.retention_mode`: `day` (neither), `week` or `dev`; `dev` is also
`jobs.opt_in_retention`, which `ops.export` reads, so only `dev` jobs can be looked at.
The Account page has "Keep new documents for 7 days by default" (`users.keep_week_default`,
`POST /account/keep-default`): when it is on, the `keep` box starts checked; each upload still
decides. The upload form says it as "Make this the default in Account" beside the box (or
"Checked because of your account setting"). The job page says when the document will be
deleted once, in its Delete group (`_job_retention.html`: the real date, that the time runs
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
person's daily page limit once no page is left ("You have converted all 150 pages you can
today. Uploads open again at ..."); before that, the hint under the file field says how
many pages are left and when the count starts again.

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
  as not converted, and the job stays "Ready"); a formula in a heading or in a table cell has
  no element of its own, so the heading or the table is the required decision
  (`source_formula_unread`), as in a LaTeX source.
- **Where pandoc is wrong or silent**: hidden text (printed by pandoc) is removed in the working
  copy and counted (`word_hidden_text`); the language of a run (dropped by pandoc) is read from
  `w:lang`, the document language is the most common one; headers and footers (dropped) are
  counted (`word_headers_footers`, optional); color (dropped) is counted from the file's runs
  (`colour_used`, optional); a font set on a run, not in a style (dropped), makes a run "Verbatim
  Char" when it is fixed-pitch; a default table style (read as a header row by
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
  too). A table too large for a grid (over 300 rows, 60 columns or 5,000 cells) is a list, one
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
  `MAX_PAGES_PER_JOB` is refused. Beamer decks are refused ("Upload the compiled PDF") until their
  switch (`FEATURE_BEAMER_SOURCE`) is on.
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
  words with no paragraph inside (a Beamer `\framesubtitle`) is a paragraph. A formula LaTeX could
  not read that a table, a heading or a caption shows as LaTeX code makes that item a required
  decision (`source.read` / `source_formula_unread`). After the walk the reader counts what no
  rule read and no entry of its skip list (`ltx_reader.SKIP`, each entry with its reason)
  covers: `SourceReport.unread_words`, `unread_pictures` and the first 12 words. Either above 0
  adds the required notice `source_unread`, whose line on the job page gives the counts and the
  first words, and the finished job has the gap note "Parts not read" (`states.gaps_of`), so
  it is "Partly converted" and never "Ready to post".
  Three more lines go through `core.page_checks` (`convert._source_lines`): `source_unplaced`
  (required: LaTeX reported errors the reader could not tie to a place, counted; the job is held
  at "Ready" with its sentence), `source_figure_missing` (required: pictures the source names
  that are not in the upload or cannot be read, counted) and `source_not_compared` (worth
  checking): no compile witness runs for a job and
  nothing prints a Word source, so the text was not compared with its printed pages, and the job
  page says so, in one sentence for both kinds, instead of "Every part the tool found was
  converted". A job stored before this has no such line and reads as before.
- **Front matter and table heads** (SW18.3, WS18.10). The title is a heading with no `\thanks`
  in it; the `\thanks` of the title is a line of its own after it ("(note: ...)"). Each author
  is one line: the name, then the lines under it (where they work, an address, an email) after
  commas, and the author's own `\thanks` as " (note: ...)" on that line, never in the name. A
  cell of words and formulas is the whole cell as math (`TableCell.latex`, the words in
  `\text{}`; `mathml`: LaTeXML's MathML for each formula and `<mtext>` for the words, through the
  sanitiser); a cell that does not pass is its text. The reader fills the fields of today's
  content model that the PDF path fills and it did not: `TableGrid.header_cols` (the leading
  columns LaTeXML wrote as `th`; nothing is guessed from the look of a table), and it counts
  the color `xcolor` sets on words (by the PDF path's own rule `text_pass.is_run_colour`) for
  the `colour_used` notice. Runs for emphasis, line breaks, notes, roles, the language of a
  span and the quotation and `babel` definitions need Element v2 (WS16.2) and WS18.2 and are not
  read yet.
- **Beamer** (`FEATURE_BEAMER_SOURCE`, off by default, needs `FEATURE_LATEX_SOURCE`): a deck is
  read through LaTeXML's `beamer.cls` binding, which writes one `ltx_slide` per overlay step. A
  frame is a heading (its title) and its content: sections are the top level, frames sit one level
  below the section they are in (the title page's title is the document title). Of a frame's
  steps only the last is written, plus any earlier step that shows something the last one does
  not (`\only`, `\alt`, a formula or picture that changes), headed "(step 2 of 3)": the rule of
  the PDF path's slide decks (docs/layout.md, "Slide decks"). Text a step covers (`\pause`,
  `\uncover`, `\visible`) is not written for that step, and a list item a pause reveals is an
  item of its own. LaTeXML 0.8.8's binding has no `block`, `alertblock`, `exampleblock`,
  `columns`, `column` or `\institute`: `source/beamer_compat.tex` gives them as plain text and is
  read first for a deck (`--preload`, mounted read-only in the sandbox). A deck counts one page
  per frame (or per figure), not by characters; `DocumentResult.origin` is `beamer` and the student
  note says "a slide deck". The spike behind it (E2) used five decks written for the purpose
  (`tests/fixtures/source/beamer/`: 20 frames, 3 to 5 overlay steps in two of them): with the
  compat file none of the 20 frames hit an unknown command (without it 3 did, 15 percent: a
  block, a column and a block with `\institute`); **no real decks were tried**, which is why the
  switch stays off.
- **One at a time.** A source conversion takes a machine-wide lock (`sandbox.exclusive`, an `flock`)
  before LaTeXML starts and others wait for it, so the sandbox's limits (4 tasks, 512 MB of address
  space each) bound the whole server and not each conversion; the worker already runs one job at a
  time, and the lock also covers a job whose abandoned conversion is still ending.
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
  and ended in over 100 errors (found by the CI job that runs the real sandbox). The sandbox puts an empty
  file over `kpsewhich` (`sandbox.run(hide=)`, `latexml.HIDDEN_FILES`), so LaTeXML uses only its own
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
- **Failure.** A source that cannot be converted fails the job with `source_failed`,
  `source_unreadable`, `source_refused`, `source_unavailable`, `source_busy` (the machine had no
  room for the conversion's tasks: "The server is busy ... Try again") `source_timeout` (the program's own time or memory limit: a macro that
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
  only when that item holds one (`SourceMark.decided`); one in a description or the authors
  stops the job. The job page names the files and commands from `Job.error_detail` (at most
  20, nullable JSON, migration `3c9a4e7d1b62`): document content, so never logged, cleared on
  "Try again" and deleted with the job. A command LaTeX did not know inside a formula, and a
  picture that is missing or of a kind not read, is a required decision on the review list with a
  sentence naming it; warnings never block.

### Several files in one upload

The upload field takes up to `access.files_per_upload(tier)` files (30 for invited people and pilots, 10 for an account made by open sign-up; `<input type="file" multiple>`;
`app.js` checks the number, each file and the total as soon as they are chosen). Each file
becomes **a job of its own**, with the course, exam and keeping choices of the form
(`routes.jobs._place_files`, `intake.store_job`), and each is held to every control an upload has:

- the probe, in a child process with its own 30 s (all the probes of one request share
  120 s, so ten files that hang cannot hold the person's upload slot for five minutes);
- the daily pages (`quota_days`, one conditional UPDATE in the job's own transaction), the
  documents waiting or converting (the same 30 or 10) and 40 kept (`intake`), checked per file: a file that
  does not fit is refused and the others still go in;
- the rate limits: the request counts once against the address (`upload`) and once per file
  against the person (`upload_user`), so ten files cost ten of the uploads a person may make
  in ten minutes: 15 for an account made by open sign-up, 60 for an invited or office account
  (`access.uploads_per_window`; the refusal says the rule and when it clears, and the upload
  form says it once with the file types); a zip counts once: below. The same file twice in
  one upload is converted and counted once (`routes.jobs._loaded`);
- the token, once, and the upload gate (one request in progress per person).

One file is answered as before (303 to its job page, or the upload form again with the
reason). Several files are answered by **post-redirect-get**: the outcome of each file is
stored for an hour under the person (`upload_results`, `web/upload_result.py`; names and
numbers, no document content, deleted with the person and by the hourly purge) and the POST
answers 303 to `GET /app/batch/{id}` (`batch.html`, status 200 whatever came of the files,
owner only, 404 for another person's or an old one; `GET /app/upload/{id}` is the old address and
redirects). The page lists the documents with their status, the large files waiting for their
pages, and the files that were not uploaded with the reason for each ("It did not use any of
your pages"). A refresh, the back
button or a bookmark opens the page again and uploads nothing; before, the page was the POST's
own response and a refresh sent every file again. The outcomes are stored, not carried in the
URL or the session cookie, because the reasons name the files and a file name never goes in a
cookie. A revised version (`revises`) replaces one document, so it takes one file.

**Word and PowerPoint among several files, and large ones.** Each file is checked on its own, so
a `.docx` or `.pptx` among the files is made into a PDF in the sandbox (above) first, one
after another, and from there on the PDF is what is probed, stored and converted:
its pages are what the quota counts and what the page limits apply to. A Word file that
cannot be used is one refusal beside the others. The conversions of one request share
`OFFICE_BUDGET_S` (180 s); a file the time ran out for is refused ("was not converted: Word and
PowerPoint files take a while ...", `office_budget`), and the probes keep their own 120 s.
A Word file whose PDF is over the page or size limit of one conversion is kept for choosing its
pages like a large PDF, as the PDF (never the Word file): its parts are named as PDFs
("Long notes (pages 1-5).pdf"). A PDF over `MAX_LARGE_UPLOAD_MB` is `too_large`. A Word file can
be a revised version if it fits one conversion; a large one cannot.

### Zip of documents and the batch page (`FEATURE_BATCH_ZIP`, `web/batch_intake.py`, `web/routes/batch.py`)

With `FEATURE_BATCH_ZIP` on, a `.zip` upload is read (`web/archive_intake.py`: the upload limit zipped,
500 entries, no links, no absolute or `..` paths, no nested zip, EPS or SVG, an
extension allowlist) and **each document in it becomes a job of its own**, through exactly what an uploaded
file goes through (`_place_files`: the probe, the page quota, the caps):

- a zip with a main `.tex` file at its root is **one LaTeX project** (the LaTeX source path takes it, docs/web.md "LaTeX source");
- otherwise every PDF is a document, and every folder with a main `.tex` file is a LaTeX project, re-zipped
  from its own files and checked again as any project is; a PDF inside a project is its figure. Anything else
  (a stray `.tex`, a picture outside a project, `.txt`) is left out, not refused; a zip with no document is
  refused ("has no PDF and no LaTeX project in it");
- **limits by tier**: one upload takes 30 documents for invited people and pilots and 10 for an account made
  by open sign-up (`access.files_per_upload`); the same number is the cap on documents waiting or converting
  at once (`intake.store_job`). Documents past the limit are refused one by one, by name, and cost nothing; a
  zip counts once, not once per document, against the upload rate limit (its documents are held to the limits
  by the quota and the cap, and the zip to its bytes);
- **memory, per request** (`batch_intake.RequestBudget`, `routes.jobs._expand_batches` and `_loaded`): one
  budget of `min(2 x MAX_UPLOAD_MB, MAX_LARGE_UPLOAD_MB)` (`UNPACKED_FACTOR` times the one-file limit,
  capped at `Settings.upload_limit_bytes`, so 100 MB with the defaults of 50 and 100) is shared by every
  zip of the request; every byte read out of any zip is charged and reading stops where it runs out (the zip
  is then `zip_limits`). Only the `.tex` files are read to find the projects (at most 24 MB, freed at once);
  each PDF and project is then read when its turn comes and let go after it, so a request holds the body
  (at most `MAX_LARGE_UPLOAD_MB`, zips included), that text, and one document (a PDF over the upload limit is
  refused by name from its header size, without being read and without counting against the budget,
  while the zip's other documents are still converted; a project is at most the budget) plus the usual
  copies an upload makes. Documents past the person's limit are only named, never read, and a zip met
  after the limit is reached is refused unopened. With the defaults that is at the peak of a request
  about 425 MB (the body 100 MB held three times over, 300 MB, the text 24 MB, one document up to
  100 MB) against 300 MB for a plain large upload, so 3 at once (the upload gate) are about 1.3 GB against
  900 MB, inside the 2 GB the web service is sized at: **a batch is now the largest consumer**, by that one
  document and the text. The cap keeps it from growing with the large-upload limit beyond that; check this
  sum against
  the gate and the memory size whenever it changes;
- every refusal of a zip (`zip_bad`, `zip_limits`, `zip_unsafe`, `zip_unsupported`, `zip_empty`,
  `batch_limit`) is a category with a sentence (`routes.jobs.batch_messages`), a row on the batch page, and
  costs nothing.

**The batch page** (`GET /app/batch/{id}`, `batch.html`, `_batch_rows.html`): the answer to an upload of
several files or a zip of documents (a zip of documents is answered by it even when it held one). One row per
document in the order sent, with its state as it is now (`documents.DocumentRow`, from "Job states" below: "Waiting",
"Converting: 2 of 5 pages done", "Needs your decisions: 3 decisions to make" with a Review link, "Ready to post" with a
Download link, a stop with "Try again" while a try is left, "Deleted on Nov 11, 2026"), then
the large files waiting for their pages and the files not uploaded. `#batch-summary` is a **polite live
region** (`role="status"`) with the counts in one sentence ("5 documents: 2 ready to download, 1 needs your
decisions, 1 converting, 1 waiting. 1 file was not uploaded."); no names. While a document is waiting or
converting, htmx polls the page with the version of what it drew (`documents.list_version` over the batch's ids):
204 while nothing changed, else the rows and the "Download all" block, with the summary rewritten **out of band**
(`hx-swap-oob="innerHTML"`), so the live region node stays and the new counts are spoken. When nothing is
unfinished the polling stops. **Download all** (`/app/batch/{id}/download`, `routes/bundle._zip_response` for
the batch's ids) is offered once nothing is waiting or converting: one zip of the batch's documents with no
decision open (the same rules as "Download all" on My documents), and the page says how many were left out for
their decisions. Above the table a "next step" line says what to do (nothing yet while documents are waiting; review the first
document that needs decisions; look at stopped ones; every document is ready) with how long ago the batch was uploaded (the
minute is part of the poll's version, so the line is never stale); documents that came out with the same title lead with their
file names. The outcomes are kept an hour (`upload_results`); past it the page is 404 and the documents
are on My documents. Axe passes on the page at 1280 and 375 CSS px (`tests/test_web_jobs_browser.py`).

### Large files in parts (`web/pending.py`, `web/routes/parts.py`, `web/ranges.py`)

A PDF over `MAX_PAGES_PER_JOB` pages or `MAX_UPLOAD_MB`, and within `MAX_SOURCE_PAGES` pages and
`MAX_LARGE_UPLOAD_MB`, is not turned away. It is kept as a **pending upload**
(`pending_uploads`: the bytes, the page count and the course, exam and keeping choices made
with it), nothing is converted or counted, and the person is sent to `/uploads/{id}`:

- **The page** says how many pages and MB the file is, what one part can hold and the pages
  left today (once), and suggests parts (`ranges.suggest_parts(total, limit, taken, left=,
  chapters=)`): as few as fit and of nearly equal size (59 pages: `1-30` and `31-59`); the first
  part is sized to the pages left today, so one is never suggested that today's pages cannot
  start (60 left, 240 pages, 100 a part: `1-60`, `61-150`, `151-240`); and where the PDF has
  top-level bookmarks (`pdf_probe outline`, read in the child process like every other look at
  the file; none or a failure means even cuts) a part ends before the latest chapter start that
  leaves it at least half the limit. The parts are a list, one label each ("Part 2: pages 5 to 8
  (4 pages)"), and the summary is whole sentences from one count (`ranges.schedule`): "Part 1
  (pages 1 to 60) starts now. Parts 2 and 3 can start after <time>, when your pages reset."
  The page does not start the later parts: the file stays and they are sent again after the reset.
  With script, two page fields and "Add part" append a
  line to the text box and "Remove" takes one out (`static/parts.js`). The box is the form's one
  field and stays under "Type the pages instead" (open without script and when something needs
  fixing): one part per line (or after a semicolon), ranges with a hyphen, ranges joined with
  commas in one part, pages numbered from 1 as in a PDF viewer. What cannot be used is said in
  words naming the part and the page ("Part 2: page 70 is not in this file, which has 59
  pages"; one typed part has no name: "Page 70 is not ..."; `ranges.parse_parts`); the preview (`ranges.preview`, `GET /uploads/{id}/preview`,
  refreshed by htmx as the box changes and drawn again after an error) marks the part that is
  wrong and still counts the others. Pages already sent are left out and cannot be sent twice.
- **Cutting.** Each part is cut out in the probe's child process (`pdf_probe extract`,
  same memory cap, 60 s), so MuPDF never touches the file in the web process, checked again
  by the probe like any upload (a part of only scanned pages is refused as a scanned
  upload is) and must be at most `MAX_UPLOAD_MB`. A part over it says so and offers the
  shrink.
- **Shrink large pictures first** (`shrink`, checked by default for a file that is large
  because of its pictures): pictures sharper than 200 dots per inch are saved at 150 as JPEG at
  quality 80 (`Document.rewrite_images`); text and equations set as text are not touched,
  unused objects of the pages left out are dropped. A figure in the converted file can look a
  little less sharp.
- **Quota and caps.** The parts are started in order, each through `intake.store_job`: its
  pages are counted against the daily quota, the cap on documents waiting and kept holds. The
  first part that does not fit stops the run, and **the file stays** (with the pages sent
  recorded in `done_pages`) so the rest can be chosen when the count starts again. The
  page names what was started and why it stopped.
- **Each part is a document** named "chapter2 (pages 31-59).pdf", with `jobs.part_group` (the
  pending upload's id) and `jobs.part_label`; its page says which pages it holds and links
  its sibling parts in page order, with a "Combine the parts" link to the combine page. Parts are separate documents; "Combine parts" on
  the results page of a part (when two or more finished parts are kept) joins the ones the
  person still keeps into one HTML file (`web/combine.py`, docs/output.md "Combining the parts
  of a long source"). The combine page says once when a part's language is assumed or mixed
  and unconfirmed, or the parts share no majority language (`CombineView.language`); each part
  keeps its own language in the file.
- **Scanned and handwritten pages (WS7.8).** With the offer on and the box not checked, the
  upload probe's count (`page_type.ImagePageCount`) is kept on the row (`pending_uploads.scans_json`)
  and the page says it in the words of every other place (`routes.jobs.scans_note`). A file
  within the limits of which more than half the pages are such pages (`ImagePageCount.mostly`) is
  kept the same way even though it is small: its page asks whether to keep those pages as
  pictures or read them, nothing is converted or counted before the answer, and the answer
  (`POST /uploads/{id}` with `whole=1` and `images=pictures|read`) makes one document with the
  file's own name and no parts. When no room for a waiting file is left, it is converted at once
  as for any file.
- **Two sizes, each named once.** "One document" is up to `MAX_PAGES_PER_JOB` pages and `MAX_UPLOAD_MB` and is
  converted as it is; "one file" is up to `MAX_SOURCE_PAGES` pages and `upload_limit_mb` and is kept here so the
  pages are chosen, each part becoming a document. The words are `uploads.one_document`, `uploads.one_file` and
  `uploads.zip_limits` (the template globals `one_document`, `one_file`, `project_zip`); no template or refusal types
  a limit as a number.
- **Retention.** The pending upload is deleted `RETENTION_HOURS` after it was made, by the
  hourly purge (`ops.retention.purge_pending`), "Discard this file" (asks first), when its last
  page has been sent, and with the person (`erase_user`). Past its time it answers 404 at
  once. At most 2 wait per person (`pending.MAX_PENDING_PER_USER`). It is not a job: not in
  the queue, not in the 40 documents a person may keep. My documents lists the waiting files.

### Several files, courses and download all

With `FEATURE_NOTATION_MEMORY` on, the course page lists the documents converted for the
course ("Documents in this course", the same list as My documents, polling
`/app/documents?course=<id>` while any is converting) and offers "Download all N ready
documents (zip)". My documents offers the same for everything the person has (when more are ready
than one zip holds the link counts what the zip has, "Download 25 of 34 ready documents (zip)", says the
limit and how many with decisions open are left out, and lists the others (the zip takes the newest first), so each can be downloaded from its own page; the Word link says "the newest 10" likewise)
(`web/bundle.py`, `web/routes/bundle.py`):

- Only a document that is **ready to post** goes in (finished, no decision open). One with
  decisions open is a draft, and the single download asks first; the zip leaves such documents
  out and says so in its `contents.txt`.
- Names are the single download's (`routes.jobs.download_filename`: the uploaded file's
  name, `Lab-3_kinematics-<id6>.html`, or the title's slug when that name has no letter or
  digit), so the copy sits next to the original and two uploads called "notes.pdf" never
  overwrite each other. Word, EPUB, Canvas, the Cartridge and the review record are named the
  same way. `contents.txt` maps each file to the upload it came from, and each document's
  review record is beside it as `records/<name>.csv` (the owner's CSV).
- It is built in memory, at most 25 documents and 80 MB of files (the rest are listed in
  `contents.txt` as not included), and with fixed timestamps so the same documents give
  the same bytes.
- Beside the HTML link, "Download all as Word (.docx)" (only where pandoc is installed) and
  "Download all as EPUB" make the same zip of those files (`?format=docx`, `?format=epub`;
  `web/routes/exports.py` `make_file`, "The Word export" in docs/output.md). A Word zip holds
  at most 10 documents, because each is a pandoc run; a document that cannot be made in the
  file type is left out and counted in `contents.txt`. Each is recorded as downloaded in that
  file type.
- It is a plain GET for the owner, like the single download: the deletion clock of the
  documents in it restarts, each counts as downloaded, a stranger gets a 404 for someone
  else's course, and with courses switched off the course route is a 404.

### Sharing a document with named people (`web/shares.py`, `routes/sharing.py`)

The owner of a finished document can let named people open it (G1). It is for an instructor who
wants a colleague or an accessibility coordinator to read it or to review it with them.

- **The owner's side.** The job page's "Share this document" opens `/jobs/{id}/share`: a
  one-line "add a person, copy the link, send it yourself", a form (email address; View or
  Review as whole-row choices, each with what it allows; the Share button has when access ends
  beside it), the people with access with "Change ... to" and "Remove ..." (an outlined danger
  button that opens the question first, as every other Remove does) per person, the document's address to copy: a selectable read-only box that wraps, so the
  whole address shows at any width (the class link's address is the same), plus a "Copy link"
  button that `static/copy-link.js` shows (with a polite confirmation; without script the box is
  copied by hand). Beside the address the page says when the document is deleted (every share
  ends then) and links to the job page's keep controls. The sign-in wording names only the
  providers this server has (`routes.sharing.sign_in_words`); the exact-address rule is under
  "Help with sharing", and an error summary sits directly above the form. Nothing is emailed; the
  owner sends the address. At most 10 people per document; the sample document and an
  unfinished one cannot be shared; the owner's own address is refused. The address is stored in
  lower case, matched ignoring letter case but as the same whole address (an alias or another
  account of the person does not match), and must be a whole address (`shares._ADDRESS`: no `*` or `?`, a dotted domain);
  there is no domain rule and no `+tag` folding.
- **The shared person's side.** They sign in as usual (Google, Microsoft, or an emailed link sent to that address) with
  that exact address, and see the document under "Shared with you" on My documents and at its
  address. A person who cannot sign in at all (not on the allowlist, in allowlist mode) cannot
  use a share.
- **Rights.** `view`: the job page (a page of its own, `job_reader.html`, below), the student
  preview, the crops, every download (HTML, Canvas, Common Cartridge, Word, EPUB), the review
  record and its CSV, all only once the document can leave without a draft banner (below).
  `review`: also the review screen, its list, the page and
  region images, bulk accept, the Symbols screen and every decision and edit, with Undo. The
  owner alone: delete, retry, title, contact, language, keep, a revised version, combining parts,
  "Download all", the course notation, and sharing.
- **Three audiences of the job page** (`views.audience_of(role)`): `owner`, `reviewer` (a
  `review` share) and `reader` (a `view` share). A reader gets `job_reader.html`: the title,
  "Shared by Name", what they can do, when it will be deleted, Open, Listen and the download
  formats (`_job_reader_body.html`, `_job_files.html`), and nothing about posting, Canvas,
  decisions, checks, the record or the owner's course. State words come from `web/states.py`
  (`being_checked` is the reader's `needs_decisions`: "The owner is still checking this
  document.", no number). A reviewer keeps the owner's page without the owner-only blocks and
  sees the same one total of open decisions (`job_page.open_decisions_line(count, audience)`).
  A reader never gets a draft: `/view` and `/listen` ask the one export-state function
  (`output.shown`, as the downloads ask `output.check`), so while a decision is open a reader
  gets the 403 page there and a draft nowhere. Every partial starts with a comment naming its
  audiences (`{# Audiences: owner, reviewer #}`); `tests/test_audit_authz.py` parses the
  includes and fails when a partial is reached by an audience it does not name. Not built: the
  "Tell the owner about a problem" and "Ask for the Review right" links (SW25) and the
  version-id line (WS20.1).
- **The settled cost** (WS10.9): once a job is done, its owner's job page says "Converting
  this document has cost $x.xx in all." from `Job.cost_usd` (the total across a re-run, whose
  caps start from `Job.cap_base_usd`), with the `usd` filter of the admin page. Nothing while
  it runs, and no one it was shared with sees it.
- **Drafts are made fresh in the checker's words.** The stored page is the student file. A
  file that leaves as a draft (the owner's or a reviewer's preview, the HTML download, the
  Canvas, Common Cartridge, Word and EPUB files made from a draft) is made again from the
  stored result with `audience="checker"` (`routes.jobs.served_html`) and marked as a draft;
  that page is not stored. See docs/output.md "Audiences of notices".
- **One check.** Every route loads its job with `job_access(session, job_id, user, need)`,
  with `need` `"view"`, `"review"` or `"owner"` (it replaced `owned_job`). A stranger or someone
  whose share was removed gets the same 404 as for an id that does not exist; a shared person
  asking for more than their right gets a 403 page. A document past its retention time is a 404
  for everyone. The share is read on every request, so removing it works on the next click.
- **Who did what.** A review edit is stored with the person who made it
  (`ReviewEdit.user_id`, as before), and the review record's "Decided by" column and its CSV
  name them (`shares.names_of`): "you" for the reader, a name for anyone else, and the owner's
  address once at the top of the record. The CSV has the "by" column in the owner's file only. Undo only takes
  back a write the person made themselves. A share applies only to a sign-in that proved the
  address (Google's verified email, Microsoft's `xms_edov`), see docs/security.md.
- **Limits and cost stay the owner's.** A model re-read a reviewer asks for (marking an
  equation, reading a table cell) counts against the owner's day allowance, spend pool and the
  document's caps, as if the owner had asked; the reviewer's own rate limits still apply.
  Retention: a viewer's download does not restart the owner's deletion clock; a reviewer's
  decisions do not (only the owner's own actions do, `routes.jobs.restart_owner_clock`).
- **Deletion.** Deleting the document or its time passing deletes its shares
  (`ops.retention.delete_jobs`); erasing a person's account deletes the shares of other people's
  documents that name their address, and their review edits, as before.
- **Not in this version.** No links that work without signing in, no expiry of its own, no
  email, no sharing a course or a list, no "shared by me" overview. An invited-only service
  still needs the person on its allowlist.
- Tests: `tests/test_job_shares.py` (the matrix of every job route against the owner, a viewer, a
  reviewer, a removed person and a stranger; the address rules; removal at once; who is
  recorded; the clock; deletion), `tests/test_audit_authz.py`, `tests/test_web_auth.py`.

### Course grants (`web/shares.py`, `routes/courses.py`, `FEATURE_COURSE_GRANTS`, WS27.1)

An owner gives a person, by the address they sign in with, the right to `view` or `review` every
document of one course, now and later. Behind `FEATURE_COURSE_GRANTS` (off in code and in the
production profile; it also needs `FEATURE_NOTATION_MEMORY`, because courses do). Off, there is no
People section, the two routes answer the same 404 as a wrong address, and a `course_grants` row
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
- **The People section** (`_course_people.html`, on `GET /courses/{id}`, owner only): the people
  and their right, the add form (the share page's words and validation, `shares._checked_person`),
  change and remove next to each person, "N of 10 people". Plain forms, no script. Nothing is
  emailed: the page says to tell the person. Remove is a POST whose answer is the question
  (`course_person_remove_confirm.html`), as for the Admin page's Block.
- **The document's share page** lists, read-only, "Through the course <name>" with the people and
  their right and a link to the course's People section. The review record is unchanged: only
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

### The class link (`web/links.py`, `routes/class_link.py`, `FEATURE_CLASS_LINK`, WS27.2)

One link an owner makes for a whole class. Behind `FEATURE_CLASS_LINK` (off): with it off there is
no section on the share page, `/s/...` answers the same 404 as any wrong address, and the public
pages are unchanged. Before turning it on read docs/deploy-railway.md, "Before `FEATURE_CLASS_LINK`
is turned on".

- **What it gives.** `GET /s/{token}` serves the published copy of the student version: the HTML
  stored as a `Blob` of kind `published` (its `element_id` is the version id of
  `web.output.version_id`), through the same serving function as `/jobs/{id}/view`
  (`routes.jobs.student_page`: the same `VIEW_CSP` sandbox). It is not a role and never passes
  through `job_access`: a token opens this one address and nothing under `/jobs/...`, signed in or
  not. No app header or footer, no `Set-Cookie` (the route never touches the session),
  `X-Robots-Tag: noindex, nofollow`, `Referrer-Policy: no-referrer`, `Cache-Control: private,
  no-store`. A wrong, paused, removed, not-yet-open or closed token gets one identical plain 404
  page; guesses are limited by address (`class_link_miss`, 20 per 10 minutes, then a 429; every
  fetch also counts against `class_link`). `open_count` goes up by one per successful GET (a HEAD, which `seo.CrawlerRequestsMiddleware`
  serves as a GET without the body, is not counted) and
  `first_opened_at` is set once; nothing identifies a reader.
- **Who may do what.** Only the owner (not a person the document is shared with, at any rank)
  makes, pauses, resumes or removes the link, or updates the published copy (`routes/sharing.py`;
  each asks `job_access` for the owner right and checks CSRF). "Remove the link" opens a
  question first (`GET /jobs/{id}/share/link/remove`, owner only): it names the document and says
  the link stops at once, its published copy is deleted and its address cannot be got back; the
  POST is unchanged. The token is made like a sign-in
  link's (`web.email_login`): 32 random bytes, and only the SHA-256 is stored (`token_hash`). The
  address is shown once, in the answer to making the link; later the page shows that a link
  exists, its label, dates, open count and published version. "Make a new link" removes the old.
  The answer is the page itself, not a redirect: a redirect could carry the address only in the
  URL or in the session cookie, which is signed but not encrypted. Making a link follows the
  one submit rule (`link.make` in `web.forms.FORMS`), so a reload of that answer, which sends the
  same form with the same request token, is answered with a redirect to the share page (no
  address) and makes no second link; a link made on purpose is a new form and a new token.
- **Ready only.** A link is made, and the copy updated, only while `output.export_state(job)` is
  ready; the copy is the HTML at that moment and an edit afterwards changes nothing a class sees
  until "Update the published copy".
- **How long.** `closes_at` is required and at most 180 days after the link is made; `opens_at`
  is optional (`links.is_live` answers "is this link open"). While a link is kept (not removed, not
  closed; a paused or not-yet-open one still keeps it) `retain_until` is the latest `closes_at`
  plus the window the document goes back to (`retention.after_link`: 24 hours for a `day`
  document, 7 days for `week`, and for `dev` its 30 days from upload or a day after the last day,
  whichever ends later), and there is no new retention mode. The document therefore runs out on
  its own clock after the link closes: nothing releases it, it never reads as expired while the
  link works or in the window after, and the purge needs no rule for links. Removing the link
  (`retention.clock_after_link`) gives the earlier retention with the clock starting at the
  removal. A document already kept longer for another reason (7 or 30 days) keeps that time: a
  link only ever extends it, and removing the link does not shorten it. A new link replaces the
  old one and the document follows the new last day; "Keep for 7 days" while a link is open makes
  the week count from the last day too (`links.extend`). The hourly purge deletes the published
  copy of every document no link keeps (`links.purge_copies`); a closed link's copy is never
  served after `closes_at` (`links.find`, `is_live`), whether or not that purge has run. A link's
  row is deleted with its document and 30 days after the link closes or is removed.
- **Table** `job_links` (migration `b7d2f4a8c613`): `id`, `job_id` (cascade), `token_hash` (unique),
  `kind` (`class` only), `label`, `opens_at`, `closes_at`, `paused_at`, `revoked_at`,
  `first_opened_at`, `open_count`, `created_at`. `ops.retention.delete_jobs` deletes the rows and
  the published `Blob` with the document.
- **Not built.** `/s/{token}/listen`, Word or EPUB through a link, a link for a named person, and
  any change to the privacy, terms or limits pages.
- Tests: `tests/test_job_shares.py` (the link as a kind of visitor, the headers and no cookie,
  owner-only, the one 404, the 180 days, ready only, publish and update, switch off),
  `tests/test_ops_retention.py`, `tests/test_web_migrations.py`, `tests/test_audit_authz.py`.

### The sample document (`web/sample.py`)

My documents offers "Try a sample first" (after the upload form for someone with no
document of their own, who is shown the form first; after the list otherwise). `POST /sample` (token, rate limited) puts a
finished **recorded conversion** in the person's list and sends them to its page; opening it
again returns the same one. It is OpenStax *Physics* 2.3 (CC BY 4.0, 13 pages, the committed
`web/demo/report.json` and `source.pdf`: a real run with the models), with the pictures
cut from its pages as a conversion cuts them (`pipeline.run.recrop`: an unconverted equation sharp
for the size of the text) and the file written by today's assembler (one h1, the dark color
scheme, the About region), once per process: the sample shows the current output, not the output
of the day it was recorded. A sample document a person already has was made by the code of that
day and is deleted with its day.

- **No model call for anyone**, no pages (no `quota_days` row) and no spend (cost 0), and it
  takes no place from the 10 waiting or 40 kept documents (`Job.is_sample`,
  `intake.live_job_count`).
- **Not in the numbers**: created already aggregated, no usage event is written for it
  (`events.is_sample`; no questions after its download), and its review actions are left
  out when it is deleted (`ops.retention`).
- **Theirs to use**: reviewing, deciding, previewing and downloading work as for any document,
  it is deleted by the same clock or by "Delete now", it cannot be named as the earlier version
  of a revised upload, and its page says what it is, where it comes from and its license.

## Job states (`web/states.py`)

One function, `states.state_of(facts)`, says what state a job is in from its stored facts:
its status, error code, tries, attempts, lease, sample flag and open decisions, and for a
finished job with an outcome code its stored result. `states.load` does the same for a list
from the jobs' columns alone. Every surface prints what it returns, and none keeps its own
words (F-033): the job page's title, status box, next steps and "What you can do", the
polled fragment's `data-title` and `data-summary` (the tab title and the browser notice),
My documents (label, badge, group, next step), the batch page, the parts listed on a
part's page, the review screen's finish line, the record (page and CSV), the retry route's
offer and the admin queue (F-213).

| Key | Label | When | Group | Next step |
|---|---|---|---|---|
| `waiting` | Waiting | queued | Working | none |
| `waiting_reset` | Waiting until 00:00 UTC | queued, today's budget spent | Working | none |
| `converting` | Converting | running, its lease current | Working | none |
| `restarting` | Restarting | running past its lease, put back after a lost attempt, or given back by a stopped worker (`jobs.given_back` above 0) | Working | none |
| `stopping` | Stopping | running, the owner pressed Cancel (`jobs.cancel_requested_at`) | Working | none |
| `canceled` | Canceled | failed with the code `canceled` | Needs you | Convert it |
| `stopped_file` | Stopped: this file cannot be converted as it is | failed by the file (encrypted, unreadable, scanned, no content, ...) | Needs you | Upload it again |
| `stopped_service` | Stopped: not caused by your file | failed by the service, a try left | Needs you | Try again (N left) |
| `stopped_no_tries` | Stopped | failed by the service with no try left, or a stop a try cannot help | Needs you | Upload it again as a new document |
| `stopped_limit` | Stopped: too large for one conversion | the job's own caps, out of memory | Needs you | Upload it again |
| `stopped_unknown` | Stopped | a missing or unknown code; names the step it stopped in | Needs you | Try again (N left) |
| `needs_decisions` | Needs your decisions | finished, decisions open | Needs you | Review |
| `partly_converted` | Partly converted | finished, none open, a gap note | Ready | Convert the missing items, or Download |
| `ready` | Ready to post | finished, none open, no gap note, and the summary says ready (below) | Ready | Download, Share |
| `ready_remains` | Ready | finished, none open, no gap note, but a part is a picture, a page is left out or a structure check failed: the message says which | Ready | Download, Share |
| `sample` | Sample | the recorded sample | its state's | Open |
| `deleted` | Deleted on Nov 11, 2026 | past its deletion time (the batch page) | Needs you | Upload it again |

A finished job's gaps (an outage, a budget stop, pages kept as pictures) are notes under
the state ("Outcome codes on finished jobs", below); a note with nothing in it is not
shown (F-319). A stopped job says nothing about decisions in its old result (F-314) and is
not offered "Keep for 7 days": only `needs_decisions`, `partly_converted`, `ready` and
`ready_remains` have something to keep (F-316). Steps are the owner's; a reviewer gets Review, a viewer none.
The badge color (`status-*` in app.css) comes from the tone and only repeats the words.
`tests/test_web_batch.py` walks every key and checks each surface prints its label.

### What was checked (SW7)

Every sentence about what was converted, checked or reviewed is made from one model,
`pipeline.checked.CheckedSummary`, by one module, `pipeline/checked_words.py`; no template
writes such a sentence. The summary is computed from the stored result (`checked.of_result`:
its elements, fixes, pages left out and the page's structure checks) and is never stored. It
holds what was converted by kind (equations in MathML, counted only when the page's sanitizer accepts the MathML, figures described or marked as
decoration, tables rebuilt or written as text, the parts not converted with their kind and page,
each shown as a picture of the original or, for an equation of a Word or LaTeX file, which has no
picture, as its LaTeX text (`Picture.as_text`), the pages left out), the structure checks (how many ran, which failed), what people did
per decision (`core.triage.review_load`: open, accepted, accepted with a check failing,
edited, kept as a picture, marked as decoration, optional notes never opened), what is never
checked, the day of the last decision and the version.

- The open count is `review_load`'s: `checked.open_required`, which `documents.open_decisions`
  (the stored `jobs.open_decisions`), `output.open_required` (the draft gate) and the state
  read, so the three never disagree.
- The state table reads it: with no gap note and nothing open, `ready` only when nothing is a
  picture, nothing is left out and no structure check failed; otherwise `ready_remains`,
  "Ready", whose message says what remains ("2 equations are shown as images that screen
  readers cannot read. 7 of 8 pages were left out."; for a Word or LaTeX file, "2 equations
  are shown as LaTeX text, not written so that screen readers can read them aloud."). The
  gate is the same either way: an equation a screen reader gets as raw LaTeX is not converted.
  With no summary (a caller that passes
  none) the job is never "Ready to post". The documents list reads the result of every
  finished job with no decision open to get this label; a job with decisions open needs only
  its stored count.
- "Every part the tool found was converted." is the sentence for a whole job, never
  "Everything was converted": ink the tool did not find is not counted until page facts exist.
  A LaTeX source whose reader left words or pictures unread (`checked.unread_of`, from
  `SourceReport.unread_words` and `unread_pictures`, SW42.4; a Word file's reader leaves a
  report with those two counts only when it left something unread) is not whole either: the student
  note and its opening notice say "14 words of the LaTeX source could not be read and are not
  in this file", the owner's lines say they "were not read", and the record says "No".
- The job page's pictures line, notes line, structure-checks line and "What was checked, and
  what was not", the before/after card's equation row and its "Yes" ("In the converted
  parts" when a part is a picture or a page is left out), the finish line ("You reviewed 3 of
  5 flagged parts, the last on October 9. 1 part kept with a check failing. 2 optional notes
  not opened."), the review screen's finish, the record and its CSV (one row per action), the
  student note and the notice that opens the student page (docs/output.md), the EPUB's
  accessibility metadata and the Canvas README's first lines all print `checked_words`.
- Old jobs: nothing new is stored. A page made before the summary existed is made again when
  it is next opened (`RENDER_VERSION` 4, `routes.jobs.current_file`), which also rewrites its
  structure checks; until then a download of an older stored page has the old footer. Its
  EPUB says "This file does not record what was converted or reviewed" and an
  `accessibilityHazard` of `unknown`.

Not in the summary yet, because nothing on this branch holds them: the page facts of each
page (type, unread ink: WS14.1, WS14.7, WS14.11), the language found (P2), page cards
(WS21.8), where a source-read document's content came from (A11, S4), `format_when` (SW9),
the record link (SW25) and the audience helper (SW16).

Not in the table yet, because nothing stored says so: the final checks of a conversion,
and "checking", "paused for an update" and "waiting its turn" (P9). "Convert it in parts" for a job that is too large and "Report
this" for an unknown stop are not offered: no route does either from a stored job.

## My documents (`web/documents.py`)

`/app` is a to-do list (UX review BW5, F-414), grouped by the state's tone ("Job states"
above): "Needs you" (finished with decisions still open, oldest first, with a "Review
next" button to the first one's review screen; then every stopped document, newest first,
its reason in its label and "Try again" as its next step while a try is left), then
"Working" (waiting, converting, restarting), then "Ready" (newest first). A summary line
counts them ("2 documents need your decisions (5 decisions in all) · 1 stopped · 1
converting · 1 ready to download"). Each row leads with the file name that was uploaded
(`DocumentRow.name`; "book.pdf, pages 31-59" for a part), because generated titles repeat
across a course's files; the document's title sits under it ("Titled “…”") when it says
something else, with pages and upload time. A title the person chose themselves (T1-7)
and the recorded sample lead with the title. The row then has the status in words, when
it is deleted automatically, and one next step (Review or Download) beside a Delete link
to the confirmation page; "Upload a revised version" is on the document's own page, not
repeated in every row. The status is the state's label ("Needs your decisions: 2
decisions to make", "Partly converted", "Stopped: not caused by your file"). When there are documents the list comes before the upload form, and
"Upload another file" beside the heading jumps to it; after a refused upload, and for
someone with no documents, the form comes first.

Only the title and the fixes are read from each stored result, through JSON paths, and
only for finished jobs. While a document is waiting or converting, htmx polls
`/app/documents` every 5 s; the list reads no stored result: the title and the number
of open decisions of a finished job are columns of the job (`jobs.result_title`,
`jobs.open_decisions`), set whenever `result_json` is assigned (a SQLAlchemy set event in
`web/db.py`), and a finished job from before them is filled in the first time the list
sees it. What the state of a finished job with nothing open and no outcome code reads of its
result is stored the same way in `jobs.state_facts` (`states.finished_facts`: what its summary
says, the converter version, and whether it has a gap note or a notice to word), so the list,
the batch page, the course page and the admin queue count name that state with `states.state_of`
and load no result; a document whose facts say it has something to word, or that has an outcome
code, has its result read as before. `list_version` (from the jobs' own columns) answers 204 when
nothing changed, otherwise the whole list is swapped. Every link in it has a stable id,
so htmx puts focus back on the same link after a swap; the list is not a live region,
but the tab title follows it ("My documents (4 of 6 finished)"). Without JavaScript a
"refresh the list" link does the same. Below 600 px each row is a block of labeled
lines instead of a table row wider than the screen (the table keeps explicit ARIA roles,
since some browsers drop a table's semantics when its display changes).

The job page's own polls (`/jobs/{id}/status` and `/jobs/{id}/progress`, every 3 s while a job
waits or converts) read no stored result either. `jobs.result_json` and `jobs.html` are the two
large columns (megabytes for a long document) and are deferred on the model (`web/db.py`):
reading a job loads neither, and the first use of one loads it, inside the session (one more
query). A detached row cannot load them, so a route reads what it needs before its session
closes, and a query that needs them for every row it returns, or a row handed out of its
session, loads them with the row (`db.LARGE_COLUMNS`). Two more columns stand in for them:
`jobs.html_version` (the render version written in the page's head, set whenever `html` is
assigned; NULL for no page, or for a row from before the column, which `Job.has_html` fills in
the first time it looks) answers "is there a page" and "was it made by an older renderer"
(`routes.jobs.current_file`, `require_done`, `output.export_state`), and `jobs.open_decisions`
(above) answers the draft gate. Only a finished job's state and summary read its result
(`states.Facts.of`, `views.job_view`): a job that is waiting, converting or stopped has none to
read, even a retried one that still holds its earlier result.

Downloads are named after the title plus the start of the job id
(`problem-set-2-kinematics-3f9a2b.html`), so two versions of a handout never overwrite
each other (UX review MF24).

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

## Product analytics (`web/analytics.py`, `web/static/analytics.js`)

Off unless `ANALYTICS_ENABLED=true`. It answers one question: did a visitor who followed a
link to the site only look at the landing page, or sign up and try the tool? PostHog Cloud (US,
project 700458, the one `harishmanoharan.com` reports to), loaded and reported through this
app's own `/m/` path so the policy stays `script-src 'self'; default-src 'self'` and nothing
is requested from another host. With it off, `/m/` does not exist and no page includes the
script.

- **Proxy.** `/m/static/*` goes to PostHog's assets host (cacheable for an hour);
  `/m/array/<token>/config(.js)` goes there too, with the browser's `Origin`, never cached;
  everything else goes to the API host with cookies and the referrer removed, only a
  `Bearer phc_...` authorization kept. The visitor's address is not sent on: there is no
  `X-Forwarded-For`, so PostHog records the relay's address (PostHog uses the capture
  request's address unless an `$ip` property is given). The "Discard client IP data" setting in
  the PostHog project drops even that; it is a setting there, not in this repo. The relay is
  rate limited per address (`analytics`: 300 calls per 10 minutes). Otherwise the same rules
  as the personal site's edge Worker.
  An upstream error is a 502; nothing waits on analytics.
- **Loader.** `static/analytics.js`, included by `base.html` (app pages only). Converted
  documents, the demo, downloads and exports are built from other code and served under
  `VIEW_CSP`; none carries it (`tests/test_analytics.py`). It does nothing unless the host is
  `readablestem.com` (or `www.`), `navigator.webdriver` is false and the browser has not
  opted out (`?notrack=1` stores `hm_notrack`, `?notrack=0` clears it, as on the personal
  site). The visitor id is kept in `localStorage`; the loader sets no cookie.
- **What is sent.** `site: readablestem` on every event; page views and page leaves; the
  funnel events `signup_completed`, `login_completed` (`provider`), `document_uploaded`
  (`page_count`, `source`), `conversion_completed` (`page_count`, `duration_s`, `status`,
  `sample`), `result_opened`, `demo_opened`. No autocapture, replay, heatmaps, dead clicks,
  exception or performance capture, no surveys or feature flags; no file name, title,
  document text, note or email in any property, and `identify` is never called. The pages
  announce events with a hidden `<span data-ph-event>` (sign-in and upload through a one-time
  entry in the session; the conversion in the job status box) or a `data-ph-event` attribute
  on a link; the loader copies only numbers, booleans and short strings from them. A direct
  visit to `/demo` (no script runs there) with the personal site's `hm_id` is sent from the
  server.
- **From the personal site.** `?hm_id=<id>` becomes the PostHog `distinctID` (it must look
  like an id) and `ref: harishmanoharan.com` is registered once; `?ref=<tag>` registers `ref`
  and `first_ref`. Both, `notrack` and `utm_*` are then removed from the address bar.
- **Before turning it on.** Production refuses `ANALYTICS_ENABLED=true` while the notice
  still says there are no analytics or does not name PostHog. The privacy page's "Cookies" section says "There are no
  analytics, advertising or third-party tracking cookies" and the usage-events paragraph
  says "No cookies or scripts are used for this". Both need rewording first (the notice is
  Harish's to write); a one-line disclosure belongs in the "Cookies" section, beside the
  sentence about the sign-in cookie.

## After a download (`web/feedback.py`)

Under the job page's download link (`templates/_after_download.html`): with decisions
open, under the draft link in `job.html`; once the file is ready to post, at the end
of "Put it in your course" in `_job_ready.html`, whose own line already links
`/help/posting` ("How to post it in your course", so the partial leaves its link out
there: `posting_link=false`). It has a link to `/help/posting` and two optional
questions, "Will you post this
for students?" (yes, no, not sure) and "About how many minutes did this save you?" (a
whole number up to 2000). They are in the page but hidden until the download link is
used (`app.js`); without JavaScript they show on the next visit, once the server has
recorded the download. Answers are stored as `will_post` and `minutes_saved` events,
once per document (a second answer keeps the first). An error (text in the minutes box)
shows on `/jobs/{id}/feedback` with an error summary and what was typed kept.

## One word for one concept (`web/strings.py`)

Every screen, message, export and email uses one word for each concept, and the labels and
terms that more than one template or module says are read from `web/strings.py` (templates
read it as the `strings` global; Python modules import it). The words:

- **check** names only an automatic check the tool ran on the file ("All 15 checks passed").
  What a person may look at is an **item** ("Decisions to make (3)", "Optional items (47)").
  The verb in advice is "look at" or "compare"; the lowest severity is "Worth a look".
- **item** is one thing in the document that the tool handled and a person can decide: an
  equation, a figure, a table, a heading. **Part** means only a page range of a large upload
  ("Convert these parts"), so the button for what was not converted is "Convert the missing
  items".
- **post** puts the finished file where students get it ("Ready to post"). **Share** gives
  named people access inside ReadableSTEM. The consent box says "Also let ReadableSTEM look at
  the results", never "share".
- **model read** is one request to the model to read something again: the action is "Ask the
  model to read it again" and the allowance line is "Model reads today: N of M". "The AI
  service" is kept only for the status page's line about the provider answering.
- **sample** is the practice document in the app ("Open the sample document"); **demo** is the
  public page `/demo`; **example** is a worked example in the showcase.
- **document**, never "job", in anything a person reads: the messages of a budget stop and
  the `readablestem ops` reports too (names in code, such as `job_usd` or `MAX_USD_PER_JOB`,
  stay). **Notification** is the browser's; **notes** are the list on the document page.
- **the model**, with no maker's name, at first mention too: the provider is configurable,
  so a fixed name could be false. Where a page must say who receives the pictures, it reads
  the name from the settings (`web/recipients.py`).
- **Needs your decision** is the state of an item that waits for a person, on the item's
  pill and in the heading of the list of such items alike.
- **Keep as image** is the one label for keeping the original picture, and the record says
  "Kept as image (your choice)". Status words are sentence case and come from `web/states.py`
  ("Not converted").

`web/strings.py` does not copy the words that already have one home: `web/states.py`,
`web/signin_words.py`, `web/exam.py`, `web/messages.py`, `web/quota.py` (`allowance_phrase`,
`PAGES_RULE`) and `web/dates.py`. The words are not tested for wording; the
review and job-page route tests look for what each control does.

## Times

Every time in the page body is a `<time datetime="...Z">` element written by the `utc`
template filter, saying the time in UTC ("Oct 9, 2026, 23:32 UTC"); `app.js` rewrites it
in the reader's time zone with how far away it is ("Fri, Oct 9, 6:32 PM CDT (in 23
hours)"), also in lists swapped in by htmx (a mutation observer looks only at the nodes that
were inserted, not at the whole page again). Without JavaScript the UTC text stays (UX
review MF16). The `utc_text` filter is the plain text, for titles and attributes.

A day with no time of day is written by one function, `web.dates.format_day` (the `day` template
filter): "October 9, 2026", or "Oct 9, 2026" with `'short'`, from a date, a time (put in UTC
first) or an ISO date. It is used for the day a version was made, a policy's date, the last day
of a class link, the offices summary's "Facts as they were on ...", the admin page's day columns, and a quota's reset time (`format_time`, "00:00 UTC"). The pipeline's
About-this-document date uses the same words (`checked_words.long_date`). Left as they were on
purpose: the operator console and `ops` reports (ISO days, for sorting and pasting), machine
`datetime` attributes and `<input type="date">` limits.

## Courses and notation (`web/routes/courses.py`, `web/notation.py`)

Only with `FEATURE_NOTATION_MEMORY` on. Off, every `/courses` route is a 404, the upload
form shows no course choice and ignores a `course` field, and the job page and review
screen show nothing about courses. The pipeline side is in docs/steps.md "Course
notation" and docs/layout.md "Bold letters in prose".

- **Courses** (`/courses`, "Courses" in the main navigation for a signed-in user while
  the flag is on): a table of the user's courses with how many symbols each has,
  and a form to add one. A name is one line of up to 200 characters, not the same as
  another of the user's courses (ignoring case); up to 50 courses. A course page lists
  its symbols (the styled letter, its words, what it means, the note, "By you" or "From a
  review", and an "Edit or remove" link), and has forms to add a symbol, rename the
  course and delete it.
- **Symbols.** Typed in any form `core.notation.canonical_symbol` understands: "bold d",
  `\mathbf{d}`, the styled letter `𝐝`, "bold omega", "double-struck R", "v with an
  arrow". All of them are one entry (one per course for each symbol). A form it cannot
  read gets "This tool cannot tell which symbol that is. Write one symbol another way,
  for example “bold d” or “\mathbf{d}”." The meaning is one of vector, matrix, set,
  operator, constant, unit or something else; the note (up to 200 characters) is for the
  instructor and never sent to a model. Up to 200 symbols per course. The add form says
  to add both forms when a course writes a letter both ways (a bold v for velocity and a
  plain v for speed): a letter listed plain too is no evidence of a lost bold.
- **Delete.** "Delete course" asks first on its own page (WCAG 3.3.4); only a POST with
  `confirm=yes` deletes the course and its symbols. Documents converted for it keep their
  results and lose only the link (`jobs.course_id` set to NULL). Removing one symbol does
  not ask: the notice after it says how to add it back.
- **Upload.** When the user has courses, the upload form has an optional "Course" choice
  ("No course" first); without any, one line links to `/courses`. The choice must be one
  of the user's courses, checked after the CSRF token and before the PDF is opened;
  otherwise the form comes back with an error and nothing is uploaded or counted. The job
  stores `course_id`. The choice's hint says, from `recipients.notation_words`, that the
  course's symbols and meanings go to the model provider (named from `model_vendor`) with
  each equation of the document, at most `MAX_CONTEXT_ENTRIES` (24) symbols with each, and
  the notes do not; the course pages carry the same sentence and who else sees the list.
- **What a document was read with.** The worker keeps the symbols it hands the pipeline
  with the finished result (`DocumentResult.notation_applied`, each symbol's key and
  meaning; `notation.applied_record`): a list, empty when the course had no symbols then,
  and none for a document with no course, a source file, or a result from before it was
  kept. The job page of a document with a course says "Read with 6 symbols from <course>"
  and lists them, to the owner and to a person who reviews it (`views.audience_of`), not to
  a reader and not on the reader page or in the student file; only the owner gets the link to
  the course. A document with no record says the notation of the course was applied and
  lists nothing, and is never filled in from the course as it is now. The record is the
  instructor's own notation: it is content, stored with the result, deleted with the job,
  and never logged or put in an event. Not built: "Convert again to apply" and the course
  page's marks on older documents.
- **Suggestions (T3-12).** Typing `\mathbf{d}` is not needed: the course page ("Symbols
  found in your documents", the course's five latest finished documents) and the finished
  job page ("Symbols found in this document", for a job with a course) list the notation
  the documents use that the course does not have yet, from `pipeline/notation_suggest.py`:
  the style commands in the LaTeX of every equation that is used in the file
  (`\mathbf`, `\boldsymbol`, `\bm`, `\mathbb`, `\mathcal`, `\mathfrak`, `\mathsf`, `\mathtt`),
  `\vec`, `\hat`, `\overrightarrow`, `\nabla` and `\hbar`, and styled letters in the
  PDF's text (a bold d the text layer gives as U+1D41D). Each row says how many
  equations use it and the first page, with a checkbox and a meaning list that starts at
  a guess (bold, an arrow or a hat: a vector; double-struck: a set, but E and P an
  operator; the nabla an operator; the h-bar a constant; anything else "something
  else"). Nothing is added until the instructor checks symbols and presses "Add the
  checked symbols to <course>" (POST `/courses/{id}/suggestions`; owner of the course, and
  of the job when one is sent; the offer is worked out again on the server, so only
  symbols the documents use are taken; a symbol the course already has is skipped). They
  are saved with source "document" ("From a document" on the course page) and used from
  the next conversion. Up to 40 are shown. Recurring macros in the instructor's own
  LaTeX source are not seen: the PDF holds the expanded symbols, so the commands above
  are what can be found.
- **Worker.** Before converting, `notation.conversion_options` loads the course's symbols
  into the run's `ConversionOptions` (the settings' flags plus `notation`). The list is
  read when the job runs, so a symbol added while it waits is used. A job without a
  course, or a course without symbols, runs with the settings' flags as before.
- **Review screen.** For an equation whose PDF text or proposal has a letter the course
  lists, the card has one line: "Your course notation: bold d is a vector." When the
  course was the reason for the decision (the PDF's text cannot show bold), a second line
  says so. After a decision that settles a styled letter, the decision's notice has one
  button, "Remember for <course>: bold ω is a vector" (bold means vector, double-struck
  means set): an edit that adds a bold or double-struck letter the proposal did not have
  (the screen's "Use bold ω" is one), or accepting a proposal the style check asked
  about whose styled letter the PDF's text does not show. Only for a job with a course,
  and a letter the course does not have yet. It is optional: nothing waits on it. The
  POST checks that the job and the course are the user's and that the course is the
  job's, adds the symbol with source "review", and goes back to the same decision with
  "Remembered for this document's course."

Course names, symbols and notes are user content: opened only by their owner (a person a
document is shared with to review sees the course's name, the symbols the document was read
with and, on the review screen, the ones that apply to an equation, never the notes), logged only
as ids and counts (`course_created`, `course_renamed`, `course_deleted`,
`notation_added` with its source, `notation_changed`, `notation_removed`), sent to a
model only as the fenced course notation block, and erased with the user
(`ops.retention.erase_user`). Every form is a plain POST with the CSRF token, with an
error summary linked to the field, so it all works without JavaScript.

## Revised versions (`web/carry.py`)

An instructor who fixes a typo and uploads the PDF again should not decide the same
equations twice. The job page's "If you change the PDF" links to `GET /app?revises=<job id>`,
the ordinary upload form with a hidden `revises` field (and the earlier document's course and
exam choice as its starting values); `POST /jobs` accepts the field only for a finished,
still-kept document of the same person (else the form comes back with "was not found", status
400, and nothing is queued). The new job stores `jobs.revises_job_id`. Nothing else about the
upload changes: its pages count against the daily quota like any other conversion.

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
The job page's "Compared with the earlier version" card says how many decisions were carried
over, how many items changed or are new, and links to the first that needs a decision; the
review screen marks a decision it carried. The card names the earlier file and does not link
to it, so it stays true when that document is gone. The card says that nothing was copied only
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
PDF (so "this page looks the same" can be answered without that PDF), and the earlier file's
name. Nothing about the earlier document's deletion time is changed by taking it. If it cannot
be taken the upload goes through as before. The worker removes it in the same transaction as
the carry (`carry_snapshot.peek`), whether or not anything carried; every deletion of a job
(`ops.retention.delete_jobs`: owner delete, purge, account erasure) deletes all its blobs, so
it goes with the job too. A job that fails keeps it until the job is deleted. It counts in the
person's stored bytes like any blob.

**Edits that are not decisions (`web/carry_edits.py`).** The review screen also changes what no
fix covers: the words of a paragraph, a paragraph made a heading, a paragraph made a sidebar
or a quotation, a paragraph left out, a picture or an equation added by hand, an image described in words, a page left out. They are carried by the same rule,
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

What was not carried is counted (`edits_dropped`, the card says "N changes you made by hand
were not made again, because the part of the page it was made on is not the same any
more") and listed by name and page under it (`edits_not_applied` in `carried_json`, the words
in `carry.NOT_REAPPLIED_WORDS`: "Page 2: words you changed"). An equation read again and a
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

## The review record (`web/record.py`, `web/routes/record.py`, T3-6)

For the person's accessibility office. `GET /jobs/{id}/record` is a page made to print
(site navigation and the buttons are hidden by `@media print`); `GET /jobs/{id}/record.csv`
has the same facts as one table. The count line reads "N decisions made by a person. M changes
to pages." (`Record.count_line`; the CSV has the two numbers as "Decisions made by a person" and
"Changes to pages made by a person"): a text edit, a heading, a picture or equation added, a
page left out or put back and the like are changes to pages, not decisions
(`record.PAGE_CHANGES`). Both are made on request from what is stored, are owner
only, and change nothing (no deletion-clock restart, unlike a download). The job page links to
both under "Record for your accessibility office".

It lists, in this order: the document (title, file name, pages, when and by whom it was
converted, the tool and pipeline version, the language, when the record was made, and
the file's version, as on the job page, `b9487b-12`); what the tool did (parts found by kind, accepted by the tool with no decision
from a person, decided by a person, still open, shown as pictures or, for a Word or LaTeX
file's equations, as LaTeX text); every review decision
(`ReviewEdit` row: when in UTC, the part, its page, what the tool had, the decision with
what an edit changed from and to (`record.change_detail`: the LaTeX, alt text, description,
heading or words before and after), by whom: "you" on the page for the reader, and for
another person a name, or for the owner (who shared the document by address) the address when
there is no name (`shares.names_of`); the owner's CSV gives the owner's address where the page
says "you", and a
reader's CSV has no "by" column, so no address reaches a CSV another person downloads); the
decisions still open; the
parts shown as pictures and why (headed "Parts not converted" when they are shown as LaTeX
text); the structure checks (how many ran, which did not pass);
**what was not checked**; what the instructor set (a chosen title, a contact line); and blank
lines for the office to sign. Every kind of change a person can make is a row with who and
when: accepted, edited or rejected decisions; text changed, a paragraph made a heading, a paragraph made a sidebar or a quotation (or given
back as neither), a picture added, an equation marked (the tool read it, a person checked), an image described in
words, a page left out or put back; clean tables accepted together in one action and a table
cell read by the model at the person's request (marks in the `ReviewEdit`'s `after`,
`review.BULK_KEY` and `MODEL_READ_KEY`); and what was carried over from an earlier version. The
summary counts the pictures and equations added, the images described and the pages left out,
and "not checked" says that the tool checked a description's form and not what it says. The
record brings the HTML file up to date first if a review write left it out of date (it lists
that file's checks), which is not a change to the document. "Not checked" is five fixed facts (no screen reader testing, the
axe test not run on the document, meaning is not checked, not tried in a course site, the PDF
itself is out of scope) plus counts from the result: the equations, figure descriptions,
headings and tables the tool accepted without a person, the decisions still open, the parts
that are pictures.

Each item the record names (a decision, a part waiting, a part shown as a picture) is a link
to that item on the review screen (`/jobs/{id}/review?item=...`, a page's own edit to that
page's tools) for a reader with the Review right; a reader with only the View right gets the
words without a link, since the screen refuses them. An item that is no longer in the
document is named with "no longer in the document" and no link. The CSV keeps the words.

It is a record and not a verdict: the page opens with a statement that it does not say the
document meets any standard or law, and neither it nor the CSV uses the word "certification"
or "compliance" (`tests/test_web_record.py` checks both). It goes when the document goes
(`ReviewEdit` rows are deleted with the job), and the page says to print it or save the CSV
first. CSV cells that start like a formula (`=`, `+`, `-`, `@`) get a quote in front; the file
starts with a byte order mark so Excel reads non-English letters right. Its columns are
`section, item, page, tool_had, decision, by, when_utc, detail`, with the sections `document`,
`summary`, `decision`, `open`, `not_converted`, `check`, `not_checked` and `handled` (the job page's
"Handled in this file" lines, made by `job_page.handled_lines`, one row each).
`docs/vendor-information.md` is the matching one-page sheet for a procurement office: what the
tool does, what happens to a document, and where it falls short. The site's own page for such an
office is `/for-accessibility-offices`; change the sheet and that page together.

## Listen as a student (`web/listen.py`, `routes/listen.py`, `static/listen.js`)

Three blind reviewers asked for a way to hear roughly what a screen reader will say before
sharing a file. `GET /jobs/{id}/listen` (access `view`: the owner and anyone the document is
shared with; a stranger gets the same 404 as for a made-up id) and `GET /demo/listen`
(public, the stored demo) show a **listening transcript** and an optional player. The
showcase site has one per example (`site/build.py` writes `examples/<id>/listen.html` when
the site is built, with the same component and the same script).

- **The transcript** is built on the server from the final HTML in reading order, with no
  model call: the page title and language, the skip link, landmarks, headings with their level
  ("Heading level 2: Kinematics"), paragraphs, lists ("List, 3 items", then each item), links ("link"
  before the text), figures (alt text, caption, the long description inside its collapsed
  section), tables (caption, size, column headers, then up to 8 rows read with their headers
  and "…N more rows"), pictures kept as images ("Image, not converted"), page breaks and
  language changes. An equation is spoken by the same speech rules as "Read aloud roughly
  as" on the review screen: the stored reading of that equation when the job has one, else the
  file's `alttext`, else `pipeline.speech` on the MathML. A reading that looks like LaTeX is
  never used (`listen.speakable`, the rule the review screen's `speakable` filter applies).
  **Role words** are plain words from the app's string table, `web/messages.py`, the one the
  review screen takes its item names from (`KIND_LABELS`: Equation, Figure, Table, Heading,
  Paragraph, List item; `LISTEN_LABELS`: "Main content", "Navigation", "Side notes", "Footer",
  "Header", "Section", "Collapsed section", "End quote", ...), never the ARIA names ("Main
  landmark", "Content information landmark"). A `<br>` is a pause (a comma in the words), and a
  `<blockquote>` closes with an "End quote" item. The contents list (`details.toc-details`
  inside its `nav`) is navigation, not a section of the document: the landmark says "Navigation,
  Contents" and the entries follow, with no "Collapsed section" item and no summary (the student
  page draws that list open wherever the browser can, and a screen reader meets the landmark and
  its list there too). Other `<details>` (a figure's long description) are still "Collapsed
  section: ...".
  **Before the lesson (F-120).** The page title, the page language, the skip link (`a.skip-link`,
  kind `skip-link`, said "Skip link: Skip to main content") and a landmark with no name that
  opens the content are marked `Item.before` by `listen._before_the_lesson`, from the items'
  kinds and never from their words; the player folds them under "Before the lesson (N)" and
  Play starts at the first item after them (`data-listen-lesson`). A page with nothing before
  its content has no fold, and a page with no such marker starts at its first heading. The
  items keep their ids.
- **Kept per job result version** in memory (`listen.CACHE`, the last 32; the key also holds a
  digest of the HTML). Nothing is stored in the database, logged, or put in a downloaded or
  exported file.
- **The page** says "Roughly what a screen reader says. Each one speaks differently: test with
  yours." Each item is a line with its role, divided by a hairline (no boxes). The items before
  the lesson (title, language, notices, license) are folded under "Before the lesson", an index
  of headings and equations is a list of links, and a filter (text and kind) narrows the list
  (script). The transcript is plain text, so it works without JavaScript and in a browser that
  cannot speak; the controls are hidden until `listen.js` finds `speechSynthesis`. The page's
  title is the document's name (`documents.document_title`, the function every page uses),
  then "Listen" ("Kinematics notes: Listen | ReadableSTEM"), for the owner and a reader alike.
  **Layout (F-465).** The transcript has the reading width (`--prose-max`) with the role as a
  small line above the text. In a window 64rem or wider a second column (`.listen-thing`)
  draws the selected item itself: the equation as MathML (`Item.thing`, from the same parsed
  MathML the reading is made from), a table's first 40 rows, or a picture. A picture whose data
  is under 150,000 characters is copied into the row; a larger one is not (a page would carry
  its images twice): the panel loads it from `/jobs/{id}/crops/{figure id}.png`, the crop the
  student page's figure was cut from, which the same people may load (view access, as for the
  page), and where there is no such address (the demo) it says "This picture is on the student
  page." It is filled by `listen.js` from the `<template data-listen-thing>` in the
  item's row when the place changes, and it is `aria-hidden`, never takes focus and is not a
  live region, so a screen reader hears the item once, from the transcript. A narrow window has
  no second column, by decision (WS23.4): below 64rem the item would have to go above or under
  the line being read, and at 320, 390 and 768 px (measured at 100% zoom; 200% only makes the
  window shorter) a figure is 890 to 1,030 px wide at its own size, so it either shrinks until
  its writing cannot be read or becomes a second scroll area, a table can be 40 rows tall, and
  the transport that sticks already takes 58 to 106 px of a short window; the transcript
  already says in words what the item is, and the "Student page" link opens it. The panel is
  not drawn there, and a large picture's `<img>` is `loading="lazy"`, so it is not fetched
  either. Every item also has a link, "Student page", to its place on `/jobs/{id}/view`
  (`Item.anchor`: the id of the element the item came from, else the nearest element before it
  that has one, else the top of the page); the demo and the showcase pages have no student page
  and show no link.
- **The player** uses the browser's Web Speech API (a static file under `script-src
  'self'`). The transport is Play (which becomes Pause), Previous and Next, and stays in view;
  Play starts at the lesson. Under "More controls": Stop, Play from the beginning, next
  heading, next equation, Follow along, speed, voice, keys. No voice at all is a line right
  under Play with "Read the transcript"; a voice off the device is a line there too once Play
  has asked about it (see Privacy).
  While the filter is on, Previous, Next and playing move through the items shown. The scroll
  offset is the transport's measured height (`--listen-sticky`, also the page's
  `scroll-padding-top`, so a focused link is never under it), so it holds at enlarged text; the
  transport sits on the `--z-sticky` layer (`tokens.css`). In a window under 32rem tall (a
  laptop at 200% or 400% zoom) only a compact bar sticks: Play or Pause, Previous, Next and the
  place, at most a third of the window; the voice line under it scrolls with the page.
  The item being spoken is marked (a bar and a tint, `aria-current`) and scrolled into
  view (instantly under `prefers-reduced-motion`). Keys (`p`, `s` or Esc, `[`, `]`, `h`, `e`)
  work only while focus is inside the page's content, never with a modifier or in a menu. State
  changes go to a polite status line; the item being spoken is not announced again. It never
  moves focus, so it does not fight a screen reader.
- **The place (SW49).** Every transcript item has a stable id from the element it was made
  from (`Item.ref`, the page's `data-listen-id`: the element's own `id`, else its tag and place
  under its parent), the same on every load of a result and unique in the page. The script
  keeps its whole state in one object and reads `data-kinds` and `data-listen-*`, never the
  words on the page. The place, speed, voice name, Follow along and Keyboard shortcuts are
  kept in the browser's `localStorage` under the document's id and result version
  (`readablestem.listen:<job>:<version>`, the demo `demo:demo`; static example pages use their
  path): ids and settings only, never text of the document. At most 20 documents' places are
  kept (the oldest dropped), and a new version of a document replaces its older entry. Every
  read and write is wrapped, so a browser with storage blocked plays with no memory. On a return
  the Play button says "Resume from item 47 of 520"; Stop keeps the place; "Play from the
  beginning" is the restart. The place is set by clicking an item, an index link (Headings,
  Equations, Pages, from the page markers) or Previous and Next, and Play starts from it. An id
  that is gone after a new version falls back to the nearest earlier item that is still there
  (the eight before it are kept as ids), then to the start. The place is `aria-current` and a
  class, never a live announcement, and focus never moves; the status line says only what the
  person did ("Place set to item 47 of 520"). The "Hear this" buttons share the script and keep
  no place.
- **Privacy.** A voice with `localService === true` is the default and speaks at once. Any other
  voice is one of two classes and Play is never switched off for either: an **online** voice
  (not local, and named as a network voice, such as Chrome's "Google ..."), and a voice **not
  known** (not local, no more said: all of Firefox's speech-dispatcher voices on Linux). The
  first Play with either asks in words and the second press of Play is the answer, kept for the
  visit; Previous, Next and the other buttons do not answer it. The words for an online voice
  say some browsers send the text to their maker; the words for one not known say only that the
  browser does not tell the page whether it runs on the device. A "Hear this" button does the
  same with its own press. The sentences are in `WORDS` at the top of `static/listen.js`.
- **Where it is offered.** The job page (beside "Preview the student version", and as the
  "Check how it sounds" step of "Before you post"), the review screen's finish line and list,
  the demo's note, the showcase examples, `/help/posting#listen`. On the review screen (split
  view, list view and "accept many") a **Hear this** button beside an equation plays the
  proposal's reading and then how the PDF's text layer reads (`speech_diff.read_text_layer`);
  beside a figure it plays the alt text, beside a heading its level and text
  (`listen.hear_for`). The landing page's "Hear the difference" has a Play button for each of its two readings (the buttons are hidden without speech or script).
- **Tests.** `tests/test_web_listen.py` (fixture HTML: equations, chemistry, tables, figures,
  a kept image, a slide deck, languages, LaTeX), `tests/test_web_listen_routes.py` (viewer
  opens it, stranger gets the 404, LaTeX never appears), `tests/test_web_listen_browser.py`
  (a stubbed `speechSynthesis`: Play, Pause, next, voices and privacy; axe), the keyboard walk in
  `tests/test_web_keyboard_browser.py`, and the route tables in `tests/test_audit_authz.py` and
  `tests/test_job_shares.py`.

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
job row's own `cost_usd` keeps counting what the dead attempt held, as before, so job caps stay
conservative. A model call now costs one more INSERT to hold and a SELECT and a DELETE to settle;
`tests/test_web_spend_holds.py` pins the crash, the lease, the start-up and the race.

## Worker (`web/worker.py`)

A thread started and stopped with the app's lifespan when `RUN_WORKER=true` (the default).
Several workers on one database are safe: a job is claimed by one conditional UPDATE (`WHERE status = 'queued'`,
after `SELECT ... FOR UPDATE SKIP LOCKED` on Postgres), so a job goes to one of them, and a job
whose worker died is requeued when its lease runs out, whichever worker notices first.

- **Claiming.** Fewest attempts first, so a retried job goes behind fresh ones; within
  that, people take turns (`web/fair_queue.py`): the owner whose latest job started
  longest ago goes first (someone never served, first of all), then oldest, then id. One
  person's ten documents never keep another person's one waiting behind all ten, and a
  person alone is served oldest first as before. The caps, retries and attempt limits are
  untouched. The queue position on the job page ("2 documents ahead of yours",
  `views.queue_ahead`) replays the same claims, also skipping the jobs of people no
  longer allowed. Postgres: `SELECT ... FOR UPDATE SKIP LOCKED` then an UPDATE in the same
  transaction. SQLite: a conditional UPDATE (`WHERE status = 'queued'`) whose rowcount
  says who won. Jobs of people no longer on the allowlist are not claimed; removing
  someone also fails their queued and running jobs with `access_removed`.
- **Idle polls.** Every `WORKER_POLL_S` (2 s) the loop does one read: is a job queued
  (the claimable kind) or has a running job's lease run out (`Worker.pending`). With
  neither it goes back to sleep, with no write, no spend snapshot and no claim attempt
  (it used to be two UPDATEs and two SELECTs in three transactions, about 130,000
  transactions and 86,000 writes a day on an idle server). Only when a lease has run out are
  the requeue UPDATEs run, and the daily budget is looked at only when a job waits.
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
- **Time limit.** `JOB_BASE_S + JOB_PER_PAGE_S * pages` (180 s + 30 s per page, so
  53 minutes for 100 pages; constants in `web/worker.py`, not settings yet). A 100-page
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
  counted rather than handing its spend to the retry. A request of the second automated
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
  | `conversion_unavailable` | The conversion's child could not start (an import failed, a library or the table model file is missing; exit status 1 or 72, or a "startup" error from it), or could not read a message the worker sent it (a "link" error, logged as `conversion_child_link_failed`). The service's fault, not the PDF's: logged at ERROR (`conversion_child_unavailable`, type only); offered "Try again"; a self-check at worker start (`conversion_child_check_ok` or `_failed`) says so early |
  | `conversion_interrupted` | The conversion's child was killed from outside twice (SIGKILL that this process did not send, SIGTERM, SIGHUP or SIGINT: the kernel's OOM killer with other work on the host using the memory, an operator, the host): the first kill is run once more (`conversion_child_retry`), so a job is not blamed on its PDF for another request's memory. The service's side, not the PDF's: offered "Try again" (bounded by `MAX_RETRIES_PER_JOB`), and the finished steps are kept for it |
  | `conversion_oom` | The conversion's child ran out of memory (`MemoryError` under its address-space cap), or the kernel's OOM killer took it on both runs (the cgroup's `oom_kill` counter in `memory.events` rose each time). Failed at once; not offered "Try again" |
  | `store_failed` | The result could not be written to the database |
  | `lease_expired` | The job was interrupted 3 times (since it was last tried again) |
  | `upload_missing` | The upload blob was gone |
  | `internal_error` | Anything else |

- **Live progress.** The converter's `ProgressEvent`s (`convert_pdf(stage_progress=)`:
  "layout", "pages" (a scan's pages read from their pictures), then "equations",
  "figures", "tables" with done and total, then "assemble" and "checks"; content-free) are
  kept per stage and written to `jobs.progress_json` as
  `{"stages": {stage: event}}`: a stage seen for the first time or just finished at
  once, other updates at most every 2 s (`worker.PROGRESS_WRITE_S`), and only while
  this attempt owns the job (otherwise the next event raises `JobCancelled`). A failed
  write is logged (`progress_write_failed`) and skipped. A requeued job starts again with
  none. Only a converter that takes `stage_progress` gets it.
- **Outcome codes on finished jobs** (`worker.result_outcome`; status `done`, results
  available, but incomplete). They are gap notes of the job's state (`states.gaps_of`,
  words from `web/outcome.py`): the state is "Needs your decisions" while any decision is
  open, else "Partly converted", never "Ready to post". A note with nothing in it is not
  shown (F-319: never "0 of N were not converted"). `ops.aggregate` counts them as
  `job error:<code>`:

  | Code | Cause | What the user is told |
  |---|---|---|
  | `budget_daily` | The daily cap ran out part way | Note "Stopped early": N of M equations and figures not converted, originals kept; "Convert the missing items" after 00:00 UTC |
  | `budget_job_usd`, `budget_job_calls` | The job's own cap ran out | Note "Stopped early": split the PDF |
  | `pages_not_converted` | Pages kept as images, not converted (handwritten, scanned, or with drawings or writing nothing could be read from), or handwriting on typed pages kept as images | Note "Pages kept as pictures": which pages are handwritten, scanned or unread, or have handwriting on typed text; that the HTML keeps it (or each one) as an image marked “Not converted”; that hidden text guessed from them was not used. No OCR advice |
  | `scanned_pages` | Jobs from before page types: some pages were only scanned images | The same sentence, for scanned pages |

  A finished job with no code whose equations, figures and tables mostly failed with
  `model_api_error` or `model_timeout` has the note "Service outage" ("The model did
  not answer for N of M ..."; read from the stored result on the job page; nothing is
  stored on the job, and it goes away once enough of them are filled in). Each of those
  items is an open decision, so the lists, which read no result, show the job as "Needs
  your decisions". "Convert the missing items" on that page tries it again ("Trying a
  document again", below).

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
parts" is, nor on a sample. The finished steps of a finished document are not kept (`forget_steps`),
so the re-run asks the model again for all of it, up to its cap, until raw answers are kept for
the job's life.

**A new run that does not finish.** A finished document that is converted again ("Convert it
again", "Read the pages kept as pictures", "Convert the missing items") keeps its result, crops,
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
| Failed with `timeout`, `lease_expired`, `conversion_unavailable`, `conversion_interrupted`, `store_failed`, `internal_error`, `budget_daily` or `model_not_configured` ("Stopped: not caused by your file"), or with a code this version does not know ("Stopped", which names the step it stopped in) | "Try again (N left)" | Stopped by something that is not about the file, or not known to be. The file's own stops (a handwritten or scanned file, `no_content`), the limits (`budget_job_*`, `conversion_oom`) and a removed account are not offered a retry: it would stop the same way. With no tries left the state is "Stopped", says how many times it was tried, and offers only "Upload it again as a new document" (F-315) |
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
  job finishes with nothing a retry could improve, its records are deleted at once; the
  rest go with the job.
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
it. It is a hint from this server's own traffic (per process, forgotten on restart), never a
gate: nothing is refused because of it.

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
  the parent never unpickles what the child sends. A model request is sent only for a model the deployment is configured with (every `*_model` setting and the fallbacks) and a schema one of the steps defines; progress must satisfy 0 <= done <= total <= `MAX_PAGES_PER_JOB`; at most `max(4, 2 x concurrency)` requests are open at once. The parent holds at most 128 MB of the child's output at once (a frame over that is refused and the job fails `conversion_crashed`, `conversion_child_frame_refused`; later frames wait on the socket), read in place without a second copy. The result comes back as JSON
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
- *Wall clock.* The worker's own limit (`job_time_limit_s`) is unchanged. At its end the worker
  cancels the attempt, the converter sees that within 0.2 s, kills the child and the job fails
  `timeout`: no thread is left behind, so `conversion_abandoned` no longer happens for a hung
  MuPDF. Deleting the job, losing the lease and shutdown cancel the same way.
- *Outcomes.* A crash, signal or exit without an answer fails the job at once as
  `conversion_crashed`, running out of memory as `conversion_oom`, CPU or wall clock as
  `timeout` (a kill from outside is run once more, then `conversion_interrupted`, offered "Try
  again"). None of the three is retried: the same PDF would do the same again, so one poison file costs
  one conversion attempt and not three lease expiries (and not three crashes of the whole
  site). "Try again" is not offered for the first two; `MAX_RETRIES_PER_JOB` still bounds any
  manual try. Errors the pipeline raises (`LayoutError`, budget, configuration) come out as the
  same errors and the same codes as before.
- *Shutdown.* SIGTERM stops the worker: the attempt is cancelled, the converter kills the child
  at its next poll (at most 0.2 s) and the lease ends now, so another instance requeues the
  job as before. The child holds no files and no connections, so killing it needs no clean-up.
  Within `GRACEFUL_SHUTDOWN_S`, `WORKER_STOP_S` and the 10 s `drainingSeconds`.
- *Cost.* A fresh process per job, so its start and imports are paid by every job (a fresh
  process also means one document is never in memory another was in). Measured on the
  development box (16 cores, other work running; fake models; a warm web process for the
  in-process figure): the 2-page `lecture_notes.pdf`, median of 7 runs, 0.43 s in process and
  2.46 s in the child (+2.0 s; with `FEATURE_TABLES` 0.36 s and 2.49 s); a 7-page paper, median of
  3 runs, 12.3 s and 13.6 s (+1.4 s; with tables 12.8 s and 14.5 s, +1.7 s). The overhead is
  about 1.4-2 s a job here, from starting Python and importing the pipeline; with
  `FEATURE_TABLES` the child also loads the table models, which `PRELOAD_TABLE_MODELS` no
  longer does in the web process (the models would only sit in memory there). On one vCPU the
  imports and the model load take longer (deploy.md, "Sizing": 4-5 s for the models alone).
- *Still in the web process.* Not conversions: the sample document's crops (`web/sample.py`,
  once per process, from a file shipped in the repository) and what the review screen cuts
  through `web/page_images.py`, which already uses the probe's child.

`Worker.run_once()` processes one job synchronously, for tests and scripts.

## The job page

Code: `web/routes/jobs.py` (routes), `web/job_page.py` (every rule and sentence),
`web/views.py` (what is read from the database), `web/outcome.py` (stops and outages),
`pipeline/source_facts.py` and `pipeline/notices.py` (what the pipeline measures and
derives), templates `job.html`, `_job_status.html`, `_job_progress.html`,
`_job_ready.html`, `_job_notices.html`, `_job_card.html`, `_job_language.html`,
`job_draft.html`. Tests: `tests/test_job_page_rules.py` (the rules on their own),
`tests/test_web_job_page.py` and `tests/test_web_job_page_states.py` (the page in every
state, the routes), `tests/test_web_job_page_browser.py` (axe at 1280 and 320 CSS px,
reflow, htmx, no JavaScript), `tests/test_job_source_facts.py`,
`tests/test_job_notices.py`, `tests/test_job_progress.py`.

From top to bottom:

1. **The status box**, a polite live region (`#job-status-region`), with the job's state
   ("Job states", above): its badge and label, its one-line message ("2 documents ahead of
   yours (1 is yours), about 3 minutes to go (an estimate). You can leave this page; it
   keeps its place.", the step it is on, "3 decisions need you before you give it to
   students.", why it stopped) and its gap notes. The state is said there once: the
   heading over the actions names the task ("Review" or "Download"), not the state again
   (F-415). The tab title follows the label. The estimate while waiting is the pages ahead (in
   the worker's claim order), what is left of the jobs converting and the job's own
   pages, at the pace of the last 20 finished jobs (start to finish, per page; 10 s a
   page with none to go by: `views.seconds_per_page`); the sentence says it is an
   estimate and can run longer. The box changes per step, not per element, so a screen
   reader hears each step once. Under it, outside the live region, a waiting or
   converting document says how long it has been ("Waiting for 3 minutes.", "Converting for
   4 minutes."; a waiting job that was tried again says nothing, since its upload is not
   when it began; `_wait_note.html`, `JobView.waiting_since`). static/app.js keeps the time
   current every half minute. Past ten minutes, or twice its own estimate, whichever is
   more (`job_page.slow_after`), a plain note appears in its own polite region: "Taking
   longer than usual. Nothing is lost." with links to the service status and an email link.
   There is no percentage and no finish time. The batch page includes the same part
   ("Uploaded 4 minutes ago.", slow after 15 minutes).
2. **The steps**, outside the live region and polled on their own: "Reading the layout:
   16 pages" (while the layout runs, "Reading the layout: 7 of 16 pages" with the step's
   progress bar: the pages whose table search is done, the part of the layout that takes
   most of its time, told by `layout.analyze(on_page=...)` through the same stage events as
   the other steps), "Found 21 equations, 7 figures and 52 headings", then, for a scanned
   document, "Reading the scanned pages: 7 of 20 pages" on a counter of its own (the pages read from
   their pictures, each counted when its answer is back or it has none
   (`image_page.run(on_page=...)`: a page is asked as soon as its picture is drawn, so the count
   moves while the next is drawn); the layout's count is done by then and never steps back),
   "Equations: 14 of 21 read
   and checked against your PDF's text", "Figures: 5 of 7 described", "Tables: ...",
   "Building the HTML file", "Running the structure checks", each "(done)" or "(in
   progress)". Without JavaScript the page shows them as they were when it loaded, with
   the "refresh the status" link and the opt-in reload.
3. **What to do next.** With decisions open: "Review 3 decisions" (the main button,
   straight to the first open decision), "Preview the student version" and "Download a
   draft (3 decisions open)", which asks first on its own page what students would get
   ("For 1 equation and 1 figure, students will get the tool's suggestion as it is. 1
   equation is an image marked "Not converted"."). The polled status links to the first
   decision as soon as the job finishes ("Start the review"), so it is one click from
   finished to deciding. With none open, the state's label (BW1, MF9) and the finish line
   from the summary ("You reviewed 3 of 5 flagged parts, the last on October 9." or "The
   tool flagged nothing in this file for review, and nobody has reviewed it."), the
   download as the main button, the student version, then **"Where will you post it?"**
   (ux2-lane-a): one flat list of the ways the file leaves the tool, each with its own
   link and the recommended one first. "A course site or any web page (Recommended)" is
   the HTML file above: upload it as a file and link it where the PDF was, as the main
   version, the PDF kept only as a labeled print copy, and do not paste it into a page
   editor, as the help page (`/help/posting`, linked there once) says. "For Canvas" is a
   plain form with an optional course number ("For Canvas (zip with images)", one sentence
   of help) with the Common Cartridge link under it, both stated as not yet tried in a
   live course. "Word" (only when pandoc is installed) and "EPUB" are plain links. Then
   "Before you post" once (read the student version through and listen to it; the notes,
   optional; what is not handled), then the two questions after a download ("After a
   download"). Deleting is a quiet button at the end of the page.

   The page is **five groups**, each under one heading, with links to them under the
   status box when a document is finished: Review and download (the status label's heading),
   Results and checks, For students (language, notation found in the document, the title
   students hear and the contact line, as sub-headings), Settings and sharing (sharing with
   a colleague, which says it is not how students get the file; and "If you change the PDF"),
   Record, and Delete (the one place retention is explained, with the real deletion date).
   A setting or a link-only block is a framed card under its group's heading, with its
   heading, one line and the link as a button: the language, the title and contact line (two
   fields side by side where there is room, each with its own Save), and the cards of Settings
   and sharing (`.link-cards`); Record is a group of its own with its two links as buttons.
   Someone a document is shared with sees only the groups that are theirs. The results
   are one line ("Found 19 equations, 7 figures and 36 headings on 13 pages.") with "Counts in
   detail" for the rest (list items, pages kept as images, decisions to make and made).

   A stopped job's explanation is in the status box, once; under it "What you can do" has
   "Try again" where it can help (`web/retry.py`) and always "Upload it again", "Back to My
   documents", "Service status" and an email link. A scanned or handwritten PDF's message
   is feature-aware (`outcome.failed_message`): with "Convert scanned or handwritten pages"
   offered it says such pages are read only when asked for and gives that route, and does not
   say the tool cannot convert them; without the option it says it cannot.
   **Every line is made in one place.** `core/page_checks.py` is the table of the lines a job can
   show (code, page or document, tier, what measures it, where it is listed, whether the record
   lists it as not checked), and `page_checks.make` is the only way a `Notice` is made: it takes
   the tier from the table and refuses a code that is not in it, so a measured fact cannot be
   left without a line, a tier or a sentence. A test keeps the table equal to the message table, and
   `notices.section` and `HANDLED_CODES` read it. The sentences stay in `messages.py`.
   The rows marked `not_checked` (hidden text, attached files, Word parts left out, drawings not
   analyzed, LaTeX errors with no place, a source not compared with a compiled copy) are also
   listed by the review record and its CSV under what was not checked
   (`record.notice_not_checked`).
4. **Not handled in this file**, **Worth a look** and **Handled in this file**:
   `pipeline.notices.current(result)` (notices derived again from the fixes as they are now,
   plus the stored ones of other codes). "Not handled" holds only what the result records as
   found and not converted; footnotes and code blocks, which are converted, are counted under
   "Handled in this file" with one line each ("2 footnotes: kept where they fall in the text",
   `notices.HANDLED_CODES`, `messages.HANDLED_MESSAGES`), and what the file does not contain is
   not listed (F-043). One sentence each from `messages.NOTICE_MESSAGES`, with the page ("Page 3:",
   "The whole document:"), "(2 times)" for a count (a message with "{count}" in it, the
   hidden-text notices, says "(1,083 characters)" in the sentence instead), and, when the
   notice has a decision, "Decide it (one of your decisions)" or "You have decided it". A
   notice never adds a decision: the table kept as an image is counted once, as its fix,
   and the pages kept as images for one reason once, as their group. A kept page is one
   line: its hidden text that was not used is said on it, and only the first page of a
   group has "Decide it"; the others say "It is decided together with page 2."
   A paragraph or list item flagged `rtl_text` or `option_labels` has a decision of its own
   (`notices.text_decisions`, reason `text.rtl_order` or `text.option_labels`; an element of
   any kind whose words the finished page lacks has `text.not_on_page` the same way,
   `notices.not_on_page_decisions`, and a heading, a table or a figure keeps its own card and
   choices): its notice is
   derived from that decision while it waits and is gone once it is made, so the job is
   "Needs your decisions" and then "Ready to post" like any other. Its review card shows the
   words as the PDF gives them (`dir="auto"`, the element's `lang`) and "Looks right"; a
   result stored before has the bare notice and keeps the job at "Ready"
   (`states._HOLDS`). A decision on the same words carries over to a revised upload
   (`carry.CARRIED_KINDS`, the words as the fingerprint).
   (`job_page.notice_lists`). The Results list counts "Pages kept as images" and
   "Handwriting kept as images" apart from the figures, the decisions name them ("the
   handwritten pages and the scanned page", never "groups of repeated figures"), and the
   waiting items say why they make fewer decisions ("pages kept as images for the same
   reason are decided together"). The finish line's heading is the status box's label:
   **Ready to post** only when the summary says so ("What was checked" above), else
   "Ready" with what remains, or "Partly converted", as on the review screen.
5. **What changed for a screen-reader user** (Beta 1 of the feature review), shown for
   results with `source_facts` (older ones have no card): up to 7 rows "Can a
   screen-reader user ... | In your PDF | In the HTML" (equations with their structure,
   bold vectors, figures, headings, lists, tables, links, the title, the language),
   chosen from what the PDF has. The PDF side says what is lost ("The symbols are there,
   on one line. In 9 of 19, the fraction bars and subscripts are gone."; the rows of an
   aligned derivation are lines of the text layer too, so only a matrix or cases loses
   "rows and columns"), says "Perhaps ... (we did not check)" for a tagged PDF, and
   never calls the text layer unreadable; there is no score. A detected or assumed
   language is not a "Yes" but "check it under Language below", and that row then comes
   before the title's. A method note says how it was measured and that the checks catch
   some equation errors, not all. **Hear the difference** shows up to four equations, picked by the
   structure their text layer loses (the most first, display ones first, each kind of
   loss once before any twice): the crop, "From your PDF a screen reader gets:" (for a
   tagged PDF "Your PDF's text layer gives:", since its tags may give more) the text
   layer read out flat (`job_page.pdf_reading`: Greek letters and symbols named, "/" as
   "slash", a styled math letter as its plain letter), what is lost ("The power is
   gone."), and "In the HTML:" the spoken reading. That text is document content: it is
   rendered for the owner only and never logged. On the committed demo PDF (13 pages,
   one real run) the card has 7 rows and its first example is Equation 2.4: "capital
   delta d capital delta t period" against "cap delta bold d over cap delta t".
6. **Results**: what was found, and decisions as the one unit everywhere (MF6, T1-3,
   T1-11): "Decisions to make" and "Decisions made" ("Decisions still open" for a person who can only view it), counted as on the review
   screen and in My documents (a group of repeated headings is one decision). A heading
   made bold text is a decision, never "shown as an image" (`job_page.shown_as_image`),
   so it does not keep a job from "Ready to post". Items are not counted, and
   there is no model cost, internal code or confidence here (cost is on `/admin`). One
   line says how many parts were accepted by the tool with an optional note nobody has
   opened (not reviewed), with a link to them. Then
   the links per kind to their first decision, and the structure checks of the file with
   their plain sentences and a disclosure, "What was checked, and what was not": the
   structure checks ran; the axe test and screen-reader testing did not.
7. **Language**, one line with a "Change" control folded behind a details element:
   "Language: English (detected; your PDF did not say)" ("from your PDF",
   "assumed; ...", "you chose it" (an assumed or mixed language is a required check: the
   job's state is "Converted: confirm the language" until this control is used,
   `web.states`); a result made before detection existed counts as
   "from your PDF" when the PDF has /Lang) and a select of the languages in
   `pipeline.language.LANGUAGE_NAMES` (35) with "Confirm this language" (when it was
   detected or assumed) or "Use this language". The POST (CSRF-checked, owner only,
   finished jobs only, only a listed language or the document's own) goes through the
   text pass's rule (`text_pass.set_document_language`): `lang` and
   `lang_source="user"`, the `lang_detected`, `lang_assumed` and `lang_mixed` notices dropped, and the
   passage languages worked out again against the new language. Then it makes the HTML
   again (`review.rerender_html`, with the day of the last decision for the student
   note) and bumps `jobs.result_version`. The language tag is not logged.
   **A file that looks cut off** (F-505, `source_facts.repair_notices`): a PDF that MuPDF had to
   repair when it opened it (a download that did not finish) and whose last pages are empty
   (page type "blank": no text, picture or drawing) gets one required notice, `file_cut_off`
   (`page` the first empty page, `count` how many, to the end of the file). The job's state is
   "Converted: the file looks cut off" and says "This file looks cut off: pages 4 to 6 are empty.
   Upload a fresh copy, or continue with pages 1 to 3." The owner has two ways on, in the section
   "The file looks cut off" (`_job_cut_off.html`): "Upload a fresh copy" (the revise path) and
   "Continue with pages 1 to 3" (`POST /jobs/{id}/cut-off`, CSRF-checked, owner only, finished jobs
   only: `notices.continue_cut_off` sets the notice's review to "none"; the student file is not
   made again). The notice is kept after the answer: `checked.cut_off_of` reads the pages from
   it, so the summary never says "Every part the tool found was converted" (state "Ready", with
   "Pages 4 to 6 of the PDF are empty ... so the rest is not in this file"), the student note
   says the pages are not in the file, and the EPUB, Word file, Canvas README, the record and
   Listen say it from the same summary. A repaired file with content on every page, or with
   empty pages only in the middle, gets the optional line `file_repaired` ("Worth a look");
   a file MuPDF did not repair raises nothing, whatever blank pages it has.
8. **For students** (`web/routes/job_settings.py`, `web/titles.py`): the title students
   hear (T1-7) and a contact line (T1-17). The title field starts with the stored
   `jobs.title_override`, else what the file's `<title>` already is
   (`assemble.document_title`, `docs/output.md` "One title": the PDF's title or first heading without its
   section number, "1 Derivatives" to "Derivatives"; "Contents" and similar names of
   parts are skipped for the first heading that is not one). Saving a different title
   stores it and makes the HTML again (`assemble.render_html(title_set=True)`): `<title>`,
   a top-level heading when the body has none, the job page heading and tab, My documents,
   the delete page and the download name. Empty, or the suggestion, clears the choice. The
   contact line is an email or an http(s) address (`titles.clean_contact`); it goes in the
   student note's "tell your instructor" sentence and in each note about something not
   converted (an equation, picture, table, figure or page), as a `mailto:` or web link
   (`assemble.contact_link`, which checks it again). The `mailto:` subject is the document's
   title and the item by kind and page ("Equation on page 3"), never its content; the body is
   empty. The link text says what it does ("Email your instructor about this equation").
   The draft a reviewer downloads has no such link: the person who checks it is not the
   student, so each note there says where the student's file has the link
   (`assemble.DRAFT_CONTACT_NOTE`).
   Nothing is sent or stored by the app. Both are CSRF-checked, owner
   only, finished jobs only; an unusable line shows the job page again, status 400, with
   the error under the field and the typed text kept. Neither is logged.
9. **Deleting**: "Delete now" at the end of the page, styled as a danger entry point
   (`button-danger-outline`); the confirmation page's button is the filled `button-danger`.
   When the document will be deleted, and "Keep for 7 days", are in this group (above).

## Review screen

Code: `web/routes/split.py` (the review screen, page images, marks), `web/queue.py` (the
decisions, numbered, in order), `web/compare.py` (what differs in an equation, crop
geometry), `web/page_images.py` and `web/pdf_probe.py` (rendering in a child process),
`web/routes/review.py` (the decision POST, Undo and the list view), `web/review.py` (rules:
order, eligibility, validation, table edits, the review version), `web/edit_check.py` (an
edit checked like a proposal), `web/speech_diff.py` (where the readings differ),
`web/return_to.py` (back to the decision after signing in again), `web/table_card.py`
and `templates/_table_card.html` (the table card), `web/messages.py` (what each code
means). Tests: `tests/test_web_review_ux.py` and
`tests/test_web_review_ux_browser.py` (the fixes from the UX review: below),
`tests/test_web_review_split.py` (the screen, deciding, older results),
`tests/test_web_review_tables.py` (the table card in every tier, its decisions and
edits, the stale-tab guard) and `tests/test_web_review_tables_browser.py` (axe at 1280
and 320 px in every state of the card, a wide table scrolling in its own box, keyboard
order, a cell changed from the keyboard, no JavaScript; `browser` marker),
`tests/test_web_page_images.py` (routes, ownership, retention, headers, a failing child),
`tests/test_web_compare_queue.py`, `tests/test_web_marks.py` (where the marks go),
`tests/test_web_review_split_browser.py` (axe at 1440 and 390 px, also on a dense page
with accepted items shown, 320 px reflow, target sizes, the selected mark inside the page
region on narrow and short screens, no JavaScript, Accept after typing, focus, shortcuts,
forced colors, an image retried; `browser` marker), and for the list view `tests/test_web_review.py` (one fix),
`tests/test_web_review_bulk.py` (order, landing, no unconditional bulk accept),
`tests/test_web_review_bulk_accept.py` (accept many at once: state filtering, CSRF, ownership,
stale page, Undo as one step; the decision filter; "Report this item"; "Leave this page out"),
`tests/test_web_scale_browser.py` (the new controls from the keyboard, axe at 1280 and 320 px,
forced colors, reduced motion, target sizes, the finish notice; `browser` marker),
`tests/test_web_review_messages.py` (every code has a sentence),
`tests/test_web_review_triage.py` (decisions, optional items, heading groups),
`tests/test_web_review_browser.py` and `tests/test_web_review_triage_browser.py`.
The review edits (T3-5, T3-7, T3-11, T3-16, below): `tests/test_web_edit_page.py` (the
words, a heading made, a picture or an equation added, the model's read under its caps),
`tests/test_web_edit_describe.py` (a description in words, pages left out),
`tests/test_web_notice_places.py` (notices that name their place),
`tests/test_web_edit_tables.py` (clean tables, not a table, a math cell read),
`tests/test_web_edit_postgres.py` (the same writes on Postgres, `postgres` marker) and
`tests/test_web_edit_browser.py` (axe at 1280 and 375 px in every new state, the keyboard,
no JavaScript; `browser` marker).

Real documents need only one to three decisions under the review policy
(OpenStax 2.1 three heading groups, the
LaTeX handout one equation), so the screen asks them one at a time beside the page they
are on. It is the Split View design Harish chose on 2026-10-08, with ideas taken from the
queue and outline prototypes.

### The review screen (`/jobs/{id}/review`)

**Top.** One short line, counting decisions (a heading group is one): "3 decisions to make."
("2 of 3 decisions left.", "All decisions made."). No instruction paragraph: the buttons say
what they do. Beside it, the decisions as numbered steps (made, current, waiting; a bar when
there are more than 12, nothing when there is one), "List view", "Symbols" and "Accept many
equations (N)" when they apply, and "Results".

**The choices come first, with what each does** (`.decision-bar`). For an equation the bar
follows the comparison and holds the recommended repair (when the checks point to one) and Accept
(or "Accept anyway" when the proposal changes the meaning), each with one line saying what it does;
the edit box, the table of differences and "Keep as image" (with what students get) come after it,
so the repair is in the first screen at laptop height. The bar sticks to the bottom of the window on
a wide screen while the decision is longer than the window. A figure, a table, text and a heading
use the same bar; the choices that give the original up ("Keep as image", "Keep without a description")
are a separate block under it, named for what students get. The markup both views share (hidden
fields, the equation's speech lines and LaTeX field, the figure's alt fields and choices, the
keep-the-original block) is in `templates/_review_shared.html`; the two layouts keep their own.
"More about this item" folds the details, the codes and the report link.

**A phone** has a Decision / Page bar, fixed at the bottom of the window when the window is at
least 32rem tall and a row above the decision in a shorter one (400% zoom on a laptop, a phone on
its side: F-412) (plain links; with script it
remembers where you were in each, so going back lands on the same place), "Fit to width" for the page
image (kept for the tab), and "Enlarge" under each picture of the PDF, which opens it in a dialog (the
image itself without script).

**The decision** (right on a wide screen, first on a phone). "Decision 1 of 3", what it is
("Equation 5, page 1, in a sentence"), its state in words ("Needs your decision",
"Decided: Edited by you"), then one sentence that says what to look at, and the item:

- *Equation*: the PDF and the proposal at the same scale. The PDF row is a crop a little
  wider than the equation (`compare.context_clip`: four font sizes of words on each side
  of an inline one), so the weight of a letter can be judged against the body text (a
  word the crop's side edges cut is painted over in the child, `--trim`, so only whole
  words show and the crop keeps its size); the proposal's MathML is drawn under it at
  the crop's scale (font size and left edge in
  `cqw` from `marks.css`). The differing symbol is outlined in both: in the crop by the
  child process (`--mark`: the glyphs of those characters inside the equation's box), in
  the MathML by a `class="flagged"` the sanitiser adds to the tokens holding it. A short
  table "What differs" gives the same in text (symbol, in the PDF, proposal, changes the
  meaning: yes or no), from the equation step's own rules (`equation_step._layer_letters`,
  `_mathml_letters`, `_letter_verdict`, `_symbol_bag`, imported, not copied): letter
  styles ("The ω is bold in the PDF (a vector) but plain in the proposal."), symbols
  ("The PDF has 8 where the proposal has 3.") and signs (minus, plus, plus-minus counted
  on both sides). Nothing of this is stored: it is worked out again from the element's
  text layer when the screen is shown. A style the text layer cannot carry is not a
  difference: a double-struck R from an MSBM font (likewise script and fraktur) is a
  plain "R" there, so for `\mathbb{R}` the screen says "The proposal has a double-struck
  ℝ. The PDF's text cannot show that style, so check it in the image." instead of
  calling the PDF's R plain (unless the R is known to come from a regular text font).
  "What differs" shows the first five rows and folds the rest under "N more differences"
  (F-077: a long array listed every number), and the LaTeX box opens tall and grows with
  its text (`field-sizing: content`, at least 6 lines, at most 60% of the window); the list
  view's box has the same live check as the split view's. The proposal is drawn in Latin Modern Math (served from `static/vendor/fonts`, see
  its README), the OpenType math font of the family LaTeX PDFs are set in: in the
  browser's default math font a plain omega is as heavy as a bold Computer Modern one.
  Under them, two readings: "Read aloud roughly as: …" (the proposal's speech text) and
  "From your PDF a screen reader gets: …" (the PDF's own text layer, `Element.text`:
  what a screen reader reads from the PDF as it is; "nothing here" when the PDF has no
  text for the equation). Like everything on the review screen, it is shown only to the
  document's owner. When the checks found a difference, the PDF's text gets a reading of
  its own, made by the same speech rules, and the words where the two readings differ
  are marked in both (`web.speech_diff`; UX review BW12): "**omega**" against "**bold
  omega**", with a line that says what the marks are. Only symbols are compared (letters
  with their style, numbers, signs and relations), never the words that carry structure
  ("to the power", "the fraction … over"), which the flat text layer cannot have; a
  style the text layer cannot carry is never marked, and multiplication and division
  style are left out as the checks leave them out. The marks are `<mark>` (bold,
  underlined, the decision tint), so they do not rest on color.
  Accept and **Keep as image**, with "Edit the LaTeX" folded (open when there is no
  proposal or an error). When the proposal *changes the meaning* (a "Yes" in the
  table), the fix comes first: a one-click **Use bold ω** (`compare.suggest_fix`: the proposal's LaTeX with
  only that letter's style changed, `\boldsymbol` for Greek, `\mathbf` for an upright
  Latin letter, `\mathbb`/`\mathcal`/`\mathfrak` for a lost letter style, or the bold
  taken off; posted as an edit, so it goes through the same checks, and offered only
  when those checks pass and the same comparison then finds no meaning-level
  difference), the edit box open, and Accept as the secondary **Accept anyway**.
  **Symbols the tool was unsure of** (a symbol the page reader named as one it was unsure of, with what else it
  may be; `Element.alternatives`, `web/reading_chips.py`, `pipeline/page_reader_build.py`):
  under the proposal, "Symbols the tool was unsure of" with one button for each other reading,
  grouped by the symbol of the page reading it replaces ("Where the proposal above has `X` (said
  "capital X"), the tool was unsure; it may be:"; "the 2nd `x`" when the symbol stands more than once). A button's words say what the choice means ("Use capital X",
  "Use Greek rho", "Use the digit 1": from the choice's kind and the way the symbol is spoken) and
  a hidden "in equation 3" says which item; beside it, how the whole equation would then be read
  aloud, tied to the button with `aria-describedby`. At most three symbols of three options. Each is
  a submit button of its own small form (`action=edit`, the whole LaTeX that choice gives), so it
  works without JavaScript and goes through the checks, the audit record and Undo of any edit; the
  notice that follows is the usual status region ("Your edit passed the required checks and was
  saved."). Nothing is selected and nothing is accepted until one is pressed: the card is the
  decision, and the choices come before the edit box and the buttons in tab order. Targets are
  44 CSS px, the text wraps, forced-colors keeps a 2 px border, and the page's reduced-motion rule
  removes transitions. They are shown only while the decision is open and only for the reading
  they were made for (`ReadingAlternatives.latex` is the fix's current LaTeX; after an edit, or an
  Undo to another reading, they are not shown), and only when there are alternatives, so nothing
  changes for a reading with no doubts. The crop beside it is the equation's own, as for any
  equation: no box for the single symbol is stored, so the symbol is named in words and not
  outlined on the picture. A chosen reading is recorded as such in the review record
  (`ReviewEdit.after["second_reader_choice"]`, a name kept for stored rows; "Edited: chose another
  reading the tool offered for one symbol"), only when the form says it was a choice and the LaTeX is one the card offered.
  **The other reading** (an equation the page reader and the crop read differently;
  `EquationFix.other_latex`, `web/reading_chips.py` `other_reading_for`): under the proposal, "The other
  reading" says why the item is asked (which of the page's reading and the close-up's is the proposal), shows the other reading's formula in the same framed row as the proposal ("Other
  reading of equation 3", focusable, scrolls sideways), how it is read aloud, and **Use the other reading**. Where
  it differs from the proposal in a few symbols (`reading_alternatives.from_reading`) the same chips as above
  follow, "Where the proposal above has `x` (said "x"), the other reading had:", the same
  `_chips` code, so typed and handwritten cards behave alike (one differing symbol is the whole reading: no
  chip repeats the button). Same rules as the chips: submit buttons of small forms (`action=edit`, the whole LaTeX
  the choice gives, form `origin=page_witness_choice`, a name kept for the stored rows), nothing selected, before the edit box in tab order, 44 CSS px
  targets, forced-colors border, ordinary checks. A choice the PDF's own text contradicts is refused like a typed
  edit, with the usual "Use my edit anyway". Shown only while the decision is open, only when the other reading
  converts and differs from the proposal. The reading belongs to the proposal it
  was made against: an edit replaces the equation (it is gone), an Undo brings both back. Recorded as
  `ReviewEdit.after["page_witness_choice"]` ("Edited: chose the other reading of this equation") only when
  the form says so and the LaTeX is one the card offered (`review.offered_latex`). Tests:
  `tests/test_web_review_other_reading.py`.
  Items read from an image of a page (`IMAGE_PAGE_REASON`) are never part of a bulk accept
  ("Accept all equations ...", "Accept all clean tables"): `bulk_accept.is_bulk_candidate` and
  `review.is_clean_table` leave them out whatever their checks say (ADR 0007, point 12). Tests: `tests/test_web_review_chips.py`,
  `tests/test_web_review_chips_browser.py` (axe, keyboard, target size, forced-colors).
- *Figure*: its image (the stored crop), the caption, and the alt text field with
  **Accept**, **Save and accept** (the reviewer's own text, one step: the figure is decided) and **Save, decide
  later** (the text is saved and the figure keeps waiting; the notice says "Saved, not accepted yet"), and, apart
  from them, **Keep without a description**: the one choice that takes the description from students who use
  a screen reader, so it needs a checkbox ("I understand: screen reader users get no description"; the server
  refuses it unchecked, `FIGURE_KEEP_ACK`). The alt-text help is for the kind of figure it is
  (`routes/review.ALT_GUIDANCE`: chart, diagram, photo, illustration, table image, other). With long descriptions on (docs/steps.md), a chart's
  data table comes right under the image (`table_html`, in a box that scrolls sideways
  and takes focus; its cells never break a number across lines, `table-view`). When its
  values were read from the image it is not in the student file: it is offered as an
  optional extra after the decision's form, never the decision, under "Optional: a data
  table for this chart" ("A data table was read from the chart image; the values may be
  off. Add it if you check them."), captioned "Data read from Figure 1; the values are
  approximate", with its own small form and **Add the data table**
  (`action=add_data_table`, `web.review.add_data_table`: sets
  `FigureFix.data_table_added`, changes nothing else, stays on the figure; an automatic
  accept with that note becomes the reviewer's own, a figure still waiting keeps
  waiting; Undo takes it out again). A table in the file (values from the PDF's text,
  or added) is shown as students get it. Then the long description in its own field
  ("Longer description for figure 1"; empty to remove it) and, for a table in the file,
  a **Remove the data table (keep the descriptions)** box, both saved with Save edit. The long description is cleaned
  and checked for length (at most `figure_details.LONG_REVIEW_MAX_CHARS`, 20,000 characters),
  a count of formulas and unconverted maths; the table cannot be edited, only removed. Accept with
  either changed is refused like a changed alt text ("You changed the longer
  description. Choose Save edit ..."). The long description field is shown when the
  figure has a long description or a table in the file, and, empty, for a chart or
  diagram described with long descriptions on but left without one (the notice
  `long_description_missing`), and for a picture of writing without a transcription (the notice
  `picture_writing_not_transcribed`), so the reviewer can write it (text a reviewer writes or
  changes for such a figure is recorded as its text, `FigureFix.transcribed`; the details then say
  "Text of Figure N"); the remove box only with a
  table in the file. A form without these fields (the list view) keeps both, and
  marking a figure decorative drops both. The list view shows the longer description
  and the data table (as students get it, or as the optional extra with its own **Add
  the data table**), with a link to change the rest on the review screen.
- *Heading group*: one card. "“Teacher Support” appears 11 times as a bold line in the
  body text size.", the first one in its band of the page (`compare.band_clip`, the
  heading outlined), the pages it is on, **Keep as headings at level 3** and **Make bold
  text**, "Choose another level" folded (open when keeping them at the proposed level
  would skip a level), and "Decide them one by one" folded below: each heading's own picture with
  **Keep heading** and **Make it bold**, on the review screen (the form sends `stay=<group key>`, so the
  reviewer comes back to the group while any heading of it waits). The band is
  snapped to whole lines in the render child (`pdf_probe.snap_band`, from the page's own
  text): the line across its top comes in whole (a box title right above a heading is
  the context that matters), a later line across its bottom is left out, the words its
  right edge would cut are painted over (each line ends on a whole word), and with
  nothing above the heading it starts just above it. Once decided, the card says what
  the headings are now ("All 11 were made bold text.") and offers the other choice again
  for all of them ("Change all 11: Keep as headings at level 3"; `scope=all`, so the
  group decision acts on every heading of the group, decided or not, and leaves alone
  the ones already that way).
- *Single heading*: its band of the page, text and level, a level select, Accept and
  **Make bold text** (or **Make plain text**, when the line is not bold in the PDF).
- *Table* (below, "The table card").
- *Pages kept as images* (handwritten, scanned, nothing readable, or handwriting on a
  typed page; docs/layout.md "Hidden text and page types"): one card for every page of
  one reason (`routes/review.py page_group_view`; their fixes share a "pg-" group key).
  It says which pages and what they are ("Pages 2 and 3 are handwritten."), what students
  get ("This tool does not convert handwriting. In the HTML each page is an image marked
  “Not converted”, so a student using a screen reader hears only that."), when "Convert
  scanned or handwritten pages" was checked and the page was tried and stayed an image,
  says instead that it could not be read this time ("Pages 1 and 2 could not be read this
  time."; `PAGE_GROUP_NOT_READ`, whatever reason the page was kept for: the fix keeps the reason
  of a page never sent, so the words come from the pass's record, `outcome.tried_pages`,
  ux-instructor row 6) and why in one more sentence ("The tool tried to read page 3 from an
  image, but the model's answer could not be used."; `reading_note`, from the page's
  `ImagePageRecord.outcome`, a code per page, never text), in the list and the one-at-a-time
  view alike. Where the outcome may change on another try (`outcome.READ_AGAIN_OUTCOMES`: a
  refusal, an unusable answer, a timeout or a service error, none of which the step cache keeps),
  the owner's card has "Read the pages again", the job's "Convert the missing parts" try
  (`/jobs/<id>/retry`), which the job page offers under the same name in its "Pages kept as
  pictures" note; the job page's note, its "Not handled" lines and each item's reason say the same
  (`messages.NOT_READ_REASON`, `NOT_READ_NOTICE`). The card shows the
  first page's image and the pages it is on, and has one button, **Keep as image** (each one's Keep as image,
  `web.review.apply_page_group`),
  with the hint "To make them accessible, type them up (for example in LaTeX or Word) and
  upload the typed version." (for pages of drawings or writing nothing could be read
  from, "describe it in your source file (for example as a figure with a description)").
  "On pages 2 and 3" links each page number. Each page of a waiting group counts the
  decision in the page strip. "Hidden text in the PDF" (folded) gives only a count of the
  hidden characters that were not used, never the text. There is nothing to accept and
  no promise of a later conversion. The wording is the beta wording.
  Under the first button, for whole pages kept as images (not handwriting on a typed page,
  whose typed text was converted), **Leave this page out of the HTML** ("Leave page 3 out of
  the HTML" for each page when there are several; `templates/_leave_out.html`). It posts to
  the page tools' omit route (`POST /jobs/{id}/pages/{n}/omit`, T3-16) with `after=review`: the
  page, its fixes and its notices move into `result.omitted`, the file says the page is not
  there, and the reviewer goes on to the next decision. The hint says that decisions still waiting on the
  page go with it, and each button says how many. It is recorded like any structural
  edit, so the notice after it has Undo, and "Put it back" in the page tools works as before.
  The last page of a document cannot be left out.

**"Reject" is named for what it does** (UX review MF14), per kind
(`routes/review.py reject_words`): "Keep as image" for an equation, "Keep without a
description" for a figure, "Keep as image" for a table, "Make bold text" or "Make plain text" for a heading, "Keep the
original" otherwise. A line under the buttons, tied to the button by
`aria-describedby`, says what that means for students ("Keep as image: Students see a
picture of the original; screen readers hear the PDF text of the equation, as written in the
PDF."; "Equation not converted" is what they hear only when the PDF has no text there),
and the notice after it and the item's state say the same in other words ("Kept as an image by
you"). The action posted is still `reject`; stored results, ops counts and the output
are unchanged.

"Details for this item" (folded) keeps the confidence, every failed check with its
sentence and code. Previous and next decision links close the card. After Accept, Save
edit or the "Reject" button the form redirects (303) to the next decision still open
after this one (`queue.next_open`, wrapping round), or to the done state, the finish
line as the job page says it (`SplitBuilder.ready`, from the job's state and
the summary): **Ready to post** or **Ready** with what remains ("2 tables are shown as
images that screen readers cannot read."), after the finish line ("You reviewed 3 of 5
flagged parts, the last on October 9."), then **Download the
HTML file**, "Preview the student version", a line on reading it through before sharing
(and the notes, optional), "How to post it in your course" and "Back to the results". A
job that stopped early shows its outcome instead, with no download button. There the
decision's heading takes focus
(`autofocus` on the `tabindex="-1"` heading, which works without JavaScript; no URL
fragment, which would cancel autofocus) and is described by a status line above it:
"Equation 1: Accepted. 2 decisions left." The page title starts with the position
("Decision 2 of 3: Review …"). A refused edit comes back on the same decision (422) with
the error summary and the field open.

**Tier, sources and the risk order (`core.triage`).** `tier_for(fix)` is the one place a tier
is decided (required, optional or none): a fix is required when the pipeline asked for a decision
(`Fix.review`, which a review never changes) or is waiting for a person whatever its stored tier
says, as in a result stored before tiers existed. Every counter and the review queue call it.
`SOURCES` is the one table of what can raise a required decision: `pipeline` (the conversion's
own steps and the reading of a scanned page), `text` (layout doubts a paragraph or list item:
`text.rtl_order`, `text.option_labels`), `source_read` (a LaTeX or Word source: a picture with no
file, a formula that could not be read) and `decoration` (a figure called decorative that nothing
proves is). Each row says whether its flags are doubts or rules and, for a row with one, its
band. A fix keeps the list of sources that raised it (`Fix.sources`, empty meaning `pipeline`,
so older results are unchanged); a second source that flags a fix already asked for adds its name
(`add_source`) and makes no second decision; a name outside the table is refused when the fix is
built. A row is added by the item that brings its source; a source with no row can raise nothing.

`risk_rank(fix)` puts a required decision in one of five bands, fixed when it is asked
(`Fix.band`, set by `stamp`: a review changes the checks and the status the band is read from,
and the numbers of the one-at-a-time view must not move). 1: nothing usable was made for content a
student cannot get another way (a formula, figure or table kept as it was, a page kept as a
picture). 2: what a student reads is or may be wrong (a failed check, a text doubt, an unproven
decoration). 3: order or structure of a page (no source raises it yet). 4: confidence under the
bar with no failed check. 5: repeated headings and other weak structure. The one-at-a-time view
(`web.queue`) walks the bands in this order and, inside a band, in page and reading order; the
list view keeps its sections by kind and orders each section the same way. Once every decision of
bands 1 to 3 is decided and some of bands 4 and 5 are left, both views say that the higher-risk
decisions are made, how many lower-risk ones are left and what they are, and that the document
stays a draft until every decision is made (`triage.stopping_line`, `queue.stopping_words`; it
never says the document can be shared, because a band 4 reading can be wrong and a document
with a decision open is a draft). `review_load` also counts required decisions by
band, by opening source and by class (`required_by_band`, `required_by_source`,
`required_by_class`).

**Target sizes.** Undo is 44 CSS px high and wide. The marks on the page image are at least 24
px (WCAG 2.5.8, overlapping no other mark) and are grown to 44 px wherever the page has room
around them (`web.marks._grow`): a mark in a quiet part of the page is a 44 px target, one
between neighbors keeps 24 px with space around it. The drawn frames do not change.

**Undo** (MF14). The status line after a decision has an **Undo** button (one Shift+Tab
from the heading that took focus). It puts back every fix the job's last review write
changed, from the `before` snapshot its `ReviewEdit` stored (status, proposal, checks and
`reviewed`; `web.review.undo_last`), re-renders the HTML once and is a write of its own
(counted, recorded as `undo` ReviewEdits), then lands on the item again ("Undone. It is
waiting for your decision again."). It undoes only "what I just did": the form carries
the version that write made, so a decision made since (in another tab) refuses it
("Nothing was undone: this document changed after this page was opened."), and an undo is
never offered for an undo. Edits stored before snapshots held the checks cannot be
undone, so Undo is not offered for them. The list view offers "Undo the last decision" the
same way.

**Your decisions apart** (MF14) **and lines that name their item** (MF15). Below the
optional items, "Your decisions (N)" (folded) lists what the reviewer decided, in the
queue's order, then any other item they changed: "Equation 1, page 1 *ω* Edited by you.",
"Repeated heading, 3 times “Teacher Support” All 3 were made bold text." Each line of
both folded lists says what the item is, not only its number: a heading's words, the
start of the alt text (60 characters), or the equation itself, small (re-serialised
MathML). The list view splits "Accepted or decided" the same way into "Your decisions"
and "Accepted automatically", and its folded summary lines name the item too.

**Edits are checked like proposals** (MF3; `web/edit_check.py`). Save edit used to run
only the LaTeX and MathML checks, so "bold ω" typed as words (read "b o l d omega"), or a
plain ω where the PDF has a bold one, was saved without a word and the warning that asked
for the decision went away. Now an edit gets what the equation step runs on a proposal:
the same cleaning, the LaTeX validators, the conversion, the MathML checks, the spoken
version, and the cross-checks against the PDF's own text (letters, digits and Greek
letters; letter styles, such as a vector's bold, and the style of each letter against its glyph's font; signs and relations; a reading that goes on past the box is compared with the glyphs it covers, `docs/steps.md`), with the step's
check names and codes. With FEATURE_NOTATION_MEMORY and a job read for a course, the
check runs with that course's notation in force (`web.notation.in_force`, the options
the run had): a letter the course writes bold is evidence for the style check where the
PDF shows no bold at all, and the spoken version reads it by its meaning ("vector d"),
as for the proposal. What fails is said in plain words, in three kinds:

- *cannot be used* (an error-level check: an unknown command, unbalanced braces, LaTeX
  that does not convert): never saved; the message names the problem without codes
  ("Your LaTeX was not saved. It has one more { than }: add the missing }.", "\omegaa is
  not a command this tool supports");
- *differs from the PDF where that changes the meaning* (the codes that make a proposal a
  required decision: `symbol_mismatch`, `text_layer_mismatch`, `style_mismatch`, `course_notation_mismatch`, `glyph_style_mismatch` (for a
  proposal these are notes, except the course's own notation, since 2026-12-05; a typed edit is held to
  all three: a person is present and has **Use my edit anyway**, and an edit has no second reading to
  settle it), `sign_mismatch`, `number_mismatch`, `case_mismatch`, `species_mismatch`, `accent_mismatch`, `mark_mismatch`
  (a bracket, comma, dot, prime or other mark the formula draws that the edit lacks, or the reverse; only for a
  formula drawn as outlines whose decode is complete)): not used. The card says what differs, in the compare table's words
  ("The ω is bold in the PDF (a vector) but plain in your edit."), and offers **Use my
  edit anyway** (the PDF's text is sometimes wrong). Choosing it saves the edit with the
  failed checks kept on the fix, and its `ReviewEdit` records `"anyway": true`;
- *small notes* (a cosmetic style, no spoken version): saved, and listed.

Saving the LaTeX, alt text or level the item already has is refused too ("Nothing
changed. Choose Accept to keep it as it is, or change the LaTeX first."), so it is never
recorded or counted as a correction. (Saving a rejected item's proposal unchanged puts it
back, as before.)

With JavaScript, the LaTeX is checked while it is typed: htmx posts it to
`/jobs/{id}/review/{element_id}/check` after a 0.6 s pause (`hx-sync` drops a request
overtaken by the next), and the server answers with a fragment (`_edit_check.html`): the
edit as it would look, roughly how it is read aloud, and the same three kinds of finding.
One short sentence goes into the field's polite live region ("Your LaTeX differs from the
PDF where it changes the meaning. The problem is listed below."), which also describes
the field, so a screen reader hears the state, not the whole list. The route stores and
logs nothing but the request line; signed out it answers 204 and leaves the page alone.
Save edit runs the same function, so the two never disagree.

**Stale tabs** (MF12). Every review write (a decision, a group decision, Undo)
counts itself on the job, inside its transaction after the row is locked
(`web.review.bump_result_version`, `jobs.result_version`), and every review form, in both
views, carries the number its page was drawn at (`version`). What refuses a form depends on
what it acts on (`routes.review.refuse_stale`). A write on one item (a decision, an edit, an
item's words, "Ask the model to read it again"), on a group's members or on the items of a many-item action (accept
many, accept the clean tables, relettering a symbol) is refused only when a write since the
page was drawn changed one of those items; the writes since are read from the `ReviewEdit`
rows, which record the number each write made, so no form field or column is added, and the
write is applied to the newest stored result under the row lock. Two tabs, or two cards decided
one after the other from one page, therefore both save. A write that depends on the whole
document is refused when anything changed: Undo, a page left out or put back, a region added
and "Not an equation". So is any write since that left no row (the tool's own, a setting
change). A form that sends no version is never refused. A refused form gets a 409, nothing
applied: the decision is shown as it is now, with "Your choice was not saved. This item was
changed in another tab or window after this page was opened. … Equation 1 is now: accepted by
you." (a group or many-item action names the items that changed) and a **Reload this page** link (by GET; reloading
the POST would only send it again). What was typed stays in the field. The notice takes
focus, like the error summary. A form without the field (a page from before this release,
a script) is not refused: the guard is for tabs, not a lock.

**When the session ends** (MF19; `web/return_to.py`). A session ends when the reviewer
signs out on another device (that ends every session of the account) and after 7 days.
A decision posted then used to give "This form has expired" or a bare 401, and sign-in
always went to My documents. Now:

- a page asked for while signed out is remembered, and signing in goes back to it
  (`auth.finish_login`), so a deep link to a decision survives sign-in. The pages are the GET
  routes whose function takes the signed-in or the admin user, collected from the routers
  when the app is made (`return_to.build_pages`), so a new page is covered with no list to
  update. A request the browser makes for a page's picture, stylesheet or status poll
  (`Sec-Fetch-Dest` other than `document`) is not remembered, so signing in never lands on
  a picture;
- a page that asks for a piece of itself in the background (htmx: the job page's two polls, My
  documents, a course's documents, a batch, the parts preview) and meets an ended session is
  sent whole to the sign-in page (401 with `HX-Redirect`). The page the browser is on (htmx's
  `HX-Current-URL`, path and query only, through the same check) is remembered, and the
  sign-in page opens with a focused notice: "Your session ended. A session ends when … Sign in
  again to come back to the same page." (`return_to.signed_out_htmx`). The live check of a
  typed equation is the exception: signed out, it answers 204 and changes nothing;
- a decision (or Undo) posted while signed out answers "Please sign in again. Your session
  ended, so this was not saved. … Sign in again to come back to the same decision.", with
  the sign-in buttons on the page; signing in lands on that decision. When the cookie
  itself expired (its CSRF token with it) the page is the same, not "This form has
  expired". The same holds for any form, not only a decision: posted with nobody signed in
  it gets the signed-out page. A form whose token is from before the reviewer signed in again
  (in another tab) says the form has expired and links **Back to the decision**;
- with JavaScript, what is typed into a decision's fields is kept as a draft in this
  tab's `sessionStorage`, under the form's address (ids only; plus the form's
  `data-draft-key` where two forms post to one address, as a table's cell form, keyed by
  the cell, and its headers form do), and put back when that
  decision is shown again, with a line under the field ("What you typed before is back
  here. It is not saved yet.") that the field's description includes. The sign-in page
  for that form says the text is kept. A draft never leaves the browser and is gone when
  the tab is closed; it is forgotten when the decision is saved (every form of that
  address), when the page is drawn with that text anyway, and on Sign out in that tab.
  When the browser has no room left for a draft (storage full), a status line under the
  form's first field says "This draft could not be saved on this device." (once; it goes
  when a draft is stored again) and the older draft under that key is dropped, so a stale
  one is not put back and nothing claims protection that is not there.
  Choosing a table cell from the list is navigation, so it keeps no draft.

Only pages of this app are remembered (the GET routes that take the signed-in or the admin
user, with a plain path and a query of ids and numbers), so it is not an open redirect:
`//elsewhere.example`, `..`, the static files and anything else are neither remembered nor
followed. It lives in the signed session cookie, which signing in clears.
The server never sends typed text back on these pages.

**Keyboard** (BW11). "Skip to the decision" is the second Tab stop (after "Skip to main
content"); it moves focus to the decision's heading, and from there the first control of
the decision is at most three Tab stops on (five from the top of the page). Focus after a
decision, an error and a refused stale write is described above.

**Optional items (M)**, folded, below the decision: each a link ("Equation 2, page 1")
and a short note ("A letter's style differs slightly; the meaning is the same."; for a
style the PDF's text cannot show, "The proposal has a double-struck ℝ, a style the PDF's
text cannot show."). Opening
one shows it in the decision's place ("Optional item", "Accepted, with a note"), still
editable, with a link back to the decision at hand.

**The page** (left on a wide screen, sticky, below on a phone). "Page 1 of 16", the pages
as numbered links with "N to decide" only where a decision is open (an open decision
counts on the page of its first heading still waiting, so the pages add up to the total),
a legend (only the kinds of mark on the page), "Show accepted (N)", and the page image
in its own named, focusable scroll region ("Page 1 image with 5 marks"). Every fix on
the page is marked by a link to it:

| Mark | Shape | Text |
|---|---|---|
| A decision still open | solid frame, numbered disc beside it (the decision's number) | "1: Equation 5, needs your decision (1 of 3)" |
| A heading group's heading on another page than the one its decision counts on ("Same decision, other page") | thinner frame, the number in an outlined disc | "1: Heading 24, “Teacher Support”, repeated heading, part of decision 1 of 3 (first on page 1)" |
| The selected one | thicker blue frame, blue disc, `aria-current` | the same |
| An optional item | dashed frame; "Note" label on hover, focus or selection | "Note: Equation 2, optional item" |
| Accepted or decided | dotted frame (a check mark on hover, focus or selection), only with "Show accepted" | "Heading 1, accepted automatically" |

So a page whose chip has no "N to decide" never shows a solid decision mark: a group
counts on the page of its first heading still waiting, and its headings elsewhere get
the lighter mark.

A mark is two boxes (`web.marks`, positions from `marks.css`; the CSP allows no inline
styles): an invisible link, the clickable area, at least 24 x 24 CSS px (WCAG 2.5.8) at
the smallest size the page is drawn (the page frame is at least 36rem wide at every
window width, about 1 CSS px per point for a Letter page, and scrolls inside its region
when narrower), and inside it a frame that hugs the item, so frames never cross the
lines above and below. On a dense page (an inline equation on every line, accepted ones
shown) links that size would overlap, and a click in the overlap would go to the wrong
item: overlapping links are pushed apart, each by part of the overlap, never so far that
a link stops covering the middle of its own item (pairs squeezed along one axis are
tried along the other). The frames stay put. The layout covers every fix of the page,
shown or not, so no subset a view shows overlaps. Only links that can ever touch are compared,
in the order all pairs would have been, and the work is bounded (`marks.TRIES_PER_MARK` pairs
tried for each mark): 200 marks that can be separated take about 12 ms, and a page whose
elements overlap each other, which cannot be separated whatever is done, stops at the bound
with those links still overlapping, as it did before after about 2.7 s of rounds. A mark's number sits left of its
frame, or for an equation in a line of text in the page margin on the same line (its
"Note" label and check mark too), so it covers no word. Numbers of neighboring lines are 22 CSS
px high and the lines 12 pt apart, so numbers that would cover each other move along their line
to a free place (`marks._space_tags`: in a margin one of the places one number wide that fit in
it, nearest first; beside a frame further left; where none fits they stay), at the sizes of the
smallest page, whatever is decided.
Each mark is a named link on the picture (its number or "Note", kind and state); there is no
second list of the marks under the image: in the sticky pane it took the room of the picture and
ran over the footer (2.4.11), and the marks and the page tabs already do its job. The pane holds
the page's heading, its tabs, the legend and the picture only; the page's notes (the reader's
notes, slips and the checks against the PDF's text) follow it as `.page-notes-area`, in the
flow of the right column on a wide screen and under the picture on a narrow one. The marks keep their own colors in forced-colors mode
(`forced-color-adjust: none` on the page frame): the page image stays white whatever the
theme, and system colors would make them white on white. The page itself never scrolls
sideways (320 CSS px included).

**Marks stylesheet.** One per page, `marks.css?page=N`, and the screen links the one of the
page it shows (and, for an equation's card, that equation's page when it is another, where its
proposal is sized under its crop). The stylesheet is a pure function of the page's inputs:
the boxes of the fixes and of the notices that get a mark, which of them are inline, how far
the page's content reaches, the page's size, the font size and box of each equation on it, and
`marks.PLACEMENT_VERSION` (bump it when `place` or the rules written from its marks change).
The `ETag` is a hash of exactly those (`PageMarks.etag` in `routes/split.py`), so it is
computed without placing a mark, and a decision does not change it: a mark's state (open,
accepted, current) is a class on its link, not geometry. What can change it is what moves or adds a
mark: an element's box, a page edit, a notice that appears or goes with a decision on text.
The screen's link carries that tag (`marks.css?page=N&v=<tag>`). When `v` is the page's current
tag the answer is `private, max-age=31536000, immutable`: the file for that address never
changes, so the browser keeps it and a decision on the same page asks for nothing (it was a
request on the way to the first paint, about 60 ms on a quiet server and more under load). A new
page, or marks that moved, is a new address. Without `v`, or with one from a screen drawn before
the marks moved, the answer is `private, no-cache`: the browser asks every time, and gets a 304
when the tag still holds. The stylesheet blocks the first paint on purpose: it is one small file (about 11 KB
raw, 2.7 KB sent, for a page of 43 marks) and a mark without its rule would show at the top of
the page image, and `app.js` reads a mark's place to scroll it into view.

**Page images.** Rendered when the browser asks, from the job's own upload, in the
upload probe's child process (`python -m readablestem.web.pdf_probe render ...`, 768 MB
address space cap, 20 s timeout; `web.page_images`), never in the web process: a page
that crashes MuPDF kills a child. Whole pages at 144 dpi (long side at most 2000 px),
regions at most 1600 px, never more than 2400 px whatever is asked. A render needs a
slot (`page_images.render_slot`), taken *before* the upload is loaded, so no waiting
request holds a copy of the PDF: two per person (a review page asks for two images at a
time; one more is refused at once with a 429 and `Retry-After: 2`, so one signed-in
user's burst cannot tie up the instance), two children at once per instance (a request
waits at most 3 s for one, then 503). A burst of 150 requests from one user now renders
two images and refuses the rest at once, and other pages stay fast. Nothing is stored
and nothing is cached: the responses carry `Cache-Control: private, no-store`
like the crops, a job past its retention time or deleted answers 404 (`job_access`), and
someone else's job 404 too. A failed render answers 503 (logged as `page_image_failed`
with a code, no content); the decision still works, and the screen says the image could
not be shown (with JavaScript) and points to the list view.

**Page sizes.** The marks need each page's size in points: `DocumentResult.page_sizes`
(0-based page -> width, height, as layout measured it) is stored with every result from
this release on. A result stored before it has none, so the screen asks the PDF once
(`sizes` in the same child, in a render slot) and stores the answer in the job's
`result_json` (only that key is added; the result still loads as before), so the next
view, its `marks.css` and its region images start no child for it; if that fails too,
the page is shown without marks ("The marks could not be placed on this page") and every
item is still in the list view.
Results stored before review tiers load as before (`default_review`), each waiting heading
then its own decision.

**The table card** (`web/table_card.py`, `templates/_table_card.html`). Tables are a
review group like the others (equations, figures, tables, headings), so a table kept as
an image is a decision the screen shows and the job can be done. The card has:

- the table in the PDF (`/regions/{id}.png`: the box layout found, outlined, with a
  little page round it snapped to whole lines like a heading's band, so the caption
  above it comes in whole) and, under it, the proposal as the student would get it:
  `pipeline.table_html.render_table`, the output's own serialiser (cell text escaped,
  math cells as MathML rebuilt from an allowlisted tree), in its own named, focusable
  box that scrolls sideways when the table is wider than the card. Its cells keep whole
  words, and every cell has a rule round it, so a cell spanning the wrong rows or
  columns shows. Its label says whether the document has it now ("Proposal, as students
  would get it", "Rebuilt, as students get it", "Proposal (the document has the image
  instead)");
- **What the checks found** (`table_card.TableCard.findings`): the step's failed checks as sentences from
  `web/messages.py` (a table check with no sentence of its own is named by the part of the table it is
  about: "A check on the header cells of this table did not pass ..."), and any structural problem of the
  proposal's grid (`core.types.grid_problems`, `web.review.GRID_PROBLEM_SENTENCES`) that no check already
  reported. Each finding has the one correction that answers it: **Use the first row as headers**, **Use
  the grid read from the PDF**, or **Change the table** (opens the folded place below). The codes stay in
  "More about this item". A failed check of the words (`table.cell_text`: `text_mismatch`,
  `cell_mismatch`, `row_mismatch`) or of a math cell (`table.math_symbols`, `table.math_signs`,
  `table.math_style` when it changes the meaning) also lists **Cells that differ**, in a list under its
  sentence: each cell by its row and column, with the nearest header in brackets where the table has
  one ("Row 3 (Ball), column 2 (Distance (m))"), the cell in the rebuilt table and the PDF's text where it
  stands. The same cells are marked in the table above (`class="cell-differs"`: a dashed frame and a ≠
  sign, so color carries nothing). The list is worked out when the card is drawn, from the proposal and
  the grid read from the PDF, by the table step's own comparison (`table_step.text_differences`,
  `maths_differences`), so a difference in spacing or in a spelling that the check folds is not listed;
  nothing is stored (a `Check` stays free of cell text). It stops at 8 cells, then says how many more
  differ. When the two grids cannot be compared cell by cell (another number of rows or columns,
  merged cells that differ, no PDF text) no list is shown: the check's sentence says why. It is
  information: it adds no choice, and Accept stores what it stored;
- **Change the table** (folded; one place for headers, a cell and the grid read from the PDF): "Cell to change", a list of every cell ("Row 4,
  columns 2 to 3: v = d / t") with **Change this cell**, a GET that comes back with that
  cell's form open and its field focused (`?item=<id>&cell=r3c1`); and **Headers**, two
  boxes, "The first row is a header" and "The first column is a header", with **Save
  headers**;
- **The grid read from the PDF**, in the same place, with a folded "Compare the grid" and **Use this grid instead**, when layout built one (`Element.table`) that
  has no structural problem and differs from the proposal: the grid, and **Use this grid
  instead**;
- **Accept** and **Keep as image** (Reject, named for what it does: "Students see a
  picture of the table, marked “not converted”; screen readers get no table to read.").
  A table kept as an image (`table_not_rebuilt`, no proposal) has **Use the grid read
  from the PDF**, when there is one (shown in the proposal's place, "Read from the PDF's
  own text and lines, without a model"), and **Keep as image**, which rejects it: the
  document keeps the flagged image with its "not converted" note. When that grid holds
  math its text gives flat (`assemble_tables.flattened_cells`: a vector arrow as a
  combining mark, a stacked fraction such as "K = ¹2mv²" for K = ½mv²), Keep as image is
  the main button, the grid's button is secondary, and a line says those cells must be
  written as LaTeX.

Every change to a table goes through the same route as other decisions (`change` is
`cell`, `headers` or `use_local`), is stored with a `ReviewEdit` and re-renders the
HTML. It is `edited` (decided) only when every required-tier check of the table as it
is now passes (`web.review.table_still_open`: any failed check but the table step's
notes); otherwise the change is saved and the decision stays open (`needs_review`, "Saved,
but a required check still fails, so the table still waits for your decision"), so one
cell put right cannot settle a table whose headers are still wrong, and a cell typed
unlike the PDF is not taken as settled. The reviewer goes on changing it, or decides
with Accept (the proposal as it is now) or Keep as image. After one the reviewer stays on the table, which is shown as it is
now, with "Go on to decision N" when it was the last change; Accept and Keep as image
move on as for other kinds. The rules (`web.review`, "tables"):

- *Headers.* A data table of two or more rows in which no cell is a header is a choice,
  whatever else the checks found (`review.headers_required`, `TableCard.needs_headers`, WS5.2;
  the grid read from the PDF after a failed model answer is the common case, and it carries a
  second finding). Accept is refused for it on the server too. The decision bar has **Use the first row as
  headers**, **Use the first column as headers** (not for a one-column table), **Use the first row
  and column as headers** and **This grid is not a table**, in place of Accept and "Accept without
  headers". The first three send the same `headers` edit as the two boxes below, and any such edit
  stores `header_source` "reviewer" ("none" again when it leaves no header cell). Checking a box makes the first row's cells column headers (`header_rows`
  1), or the first column's body cells row headers (`header_cols` 1); unchecking makes
  them data cells again (a full-width section heading stays one). A model may mark the
  first column's cells without the count; the box is then checked. The same boxes as
  before are refused ("The headers are already like that").
- *A cell.* Its text is cleaned as alt text is (invisible format characters removed,
  whitespace collapsed), at most 1,000 characters, and escaped when written; a math
  cell's LaTeX goes through an equation edit's checks (`web.edit_check.check_cell_edit`:
  `read_latex` (`\ce` written out, then `clean_latex`), the LaTeX and MathML checks, the spoken version, and the cross-checks
  against the PDF's text in that cell, `table_step.cell_text_layer`: letters, digits and
  Greek letters, a letter's style, signs). LaTeX that differs from the PDF where that
  changes the meaning is refused with **Use my edit anyway** on the cell's form, as for
  an equation (the failed checks stay on the fix and the ReviewEdit records the choice).
  Its plain text stays as the serialiser's fallback. A cell of the grid read from the PDF
  whose math its text gives flat is edited as LaTeX too (its hint quotes the flat
  text). Text typed into an empty cell of the header row or column makes it a header.
  The same text again is refused.
- *Structure.* An edit that would give the grid a structural problem it did not have is
  refused with what it would break ("The headers were not saved. The headers would
  cover the whole table, leaving no row or column for data."): the first row of a
  one-row table, a header row whose cell spans into the body. A problem the proposal
  already had is left for the reviewer to judge and does not block a cell.
- *The grid read from the PDF* replaces the proposal with a copy of `Element.table`; the
  fix keeps its reason (`table_not_rebuilt`), so ops still counts why it was asked, but
  the card and the list no longer show it: the table is converted now. Its words are the
  PDF's own, so the notice does not say it passed the checks ("Its words are the PDF's
  own, so the checks could not compare them with anything: check it against the
  image"). Flattened math in it is the error `table.math` `flattened_maths`: it cannot
  be accepted as it is, the decision stays open, and the document keeps the image
  (`data-reason="flattened_maths"`) until those cells are LaTeX.

After a table edit the fix's checks are the ones the review ran, as after an equation
edit: a math cell's LaTeX and MathML checks, and the table step's own checks of the
table as it is now (`web.review.table_checks`, which runs
`pipeline.table_step.table_checks(grid, element)`: structure and headers, agreement
with the grid read from the PDF, the cells' words, the math cells). So a finding stays
on the card until the cell is put right, and a failed one is a warning on the change
("1 check gives a warning"), never a refusal. Nothing about a table is logged but
codes: the `review` event gets `change=cell|headers|use_local`.

A table the model judged not a table of data (`table_step`: `written_as_text`, an
optional note) is shown as students get it, its text in reading order ("As students get
it: text, not a table"), with "Use this grid instead" (the grid read from the PDF, a
table again) and Keep as image; its cells and headers are not changed as text ("use the
grid read from the PDF first"). The list view offers "Use the grid read from the PDF"
for it too. A grid of numbers the model called not a table is not written as text: its
values would lose their columns, so the grid read from the PDF is proposed as a table,
a decision (`numbers_not_a_table`).

**Rough edges** (T3-11). *Accept all N clean tables*: with two or more tables that wait although
nothing was found wrong with them (`web.review.is_clean_table`: a data table with a proposal, no
failed check of any kind, no structural problem, no math the PDF gives flat), one button on a
waiting table's card and above the list view's tables (`POST /jobs/{id}/tables/accept-clean`)
accepts them all in one write, one `ReviewEdit` each, one Undo for all; a table with a finding
or kept as an image is never in it. *This grid is not a table* (`change=not_a_table`): the
table is written as text, one cell after another (a description list for a term and its text,
a list for short terms, else a paragraph a cell), from the grid read from the PDF's own words
when there is one (`table_step.text_grid`), else the proposal's; refused for a grid with no
text or flattened math (keep the image); it settles the decision (`edited`), and "Use this
grid instead" makes it a table again. *Read this cell with the model*: in a math cell's form,
when the cell has a place on the page (its own box, or the box of the cell of the grid read from
the PDF in its place), the equation step reads that crop (`POST
/jobs/{id}/tables/{element}/read-cell`, the controls of "What the model costs here" above) and
what it read goes through the cell's edit checks as if typed: saved when it passes, else shown
in the cell's box with what differs from the PDF (and "Use my edit anyway").

With keyboard shortcuts on (they are on by default), A accepts a proposed table (or, when
only the headers are missing, says there is nothing to accept: the card is a choice of headers, WS5.2) and E
opens "Change the table" at the cell list. In the list view a table card shows its crop, the proposal (or the grid
read from the PDF) and Accept, Keep as image, Use the grid read from the PDF;
headers and cells are changed on the review screen ("open it on the review screen").

**Stale tabs.** The table card's forms carry the review version like every other form
("Stale tabs" above, one guard: `web.review.is_stale` and `bump_result_version`). A
stale table form gets the same 409 page; a cell being changed opens again with what was
typed. Without the guard a cell changed by its place in the grid could land on another
cell once a tab elsewhere had changed the table.

**Accept never drops an edit.** Accept and Save edit share a form; Accept keeps the
proposal and never used the fields, so a correction typed and then accepted out of habit
was lost without a word. Accept with the LaTeX, the alt text, "Decorative" or the level
changed from the proposal is refused on that field ("You changed the LaTeX. Choose Save
edit to use your change, or undo it to accept the proposal."), the change kept in the
field and Save edit made the main button; nothing is saved. Fields the form did not send
are not compared (both views).

**JavaScript** (`static/app.js`, and htmx for the live check) only enhances: it scrolls
the page region so the selected mark is in its visible box, working inside the region
only (stacked, the region starts below the window, and a window term used to scroll it
to its end, against the part of the page region that is in the window; the window is never
moved on load, because side by side the page pane is sized to the space under the header
(`--page-top`, measured by `app.js`, read by `.page-area` in `app.css`)), asks once more after
1.5 s for an image that was refused for a moment and only then says the page image could
not be shown, makes "Save edit" the main button once a field of the decision is changed,
keeps a draft of what is typed in this tab (above), and offers keyboard shortcuts: N next
decision, P previous, A accept, E go to the edit field. They are on until turned off (the
keys are listed beside the switch, "Use keyboard shortcuts"; the choice is stored in
`localStorage` as "on" or "off", nothing stored means on; WCAG 2.1.4). A key does nothing
with Ctrl, Alt, Meta or Shift held, while an input method is composing, behind an open
dialog, or while focus is in a text field, text area, select, or editable region. A key with
nothing to act on says so in the status line (`#decision-notice`, `role="status"`, the one
the saved notice uses; it is on the page empty when nothing was saved). A never presses
"Accept anyway" (marked `data-anyway`): it moves focus to
that button and says why. On a page card (`data-card="page"`) A does nothing and says the
choice needs a Tab and a press. After N or P, focus goes to the new decision's heading (a
flag in `sessionStorage`), as it does after a saved decision. On each card the choices come
first after the heading (equation, heading, text, figure, table, repeated-heading and page
cards), so Accept is at most three Tab stops from the heading.

**A group the page advises as bold.** On a repeated-heading card where the page advises bold
text, "Keep as headings" is the other choice (`data-anyway="advice"`), so A does not press it:
focus goes to the button and the status line says the page suggests the other choice. The
keyboard browser test runs this path on a group labeled "Solution".

**Known limits of the review screen.**

- The list view has no keyboard shortcuts and its cards are not reordered. The shortcuts
  act on the one card the review screen shows (`#decision`, its `.decision-nav` links, the key
  list written from that card). The list view has no such card: every card is on the page at
  once, the heading group's buttons are not marked `data-role="accept"`, and N and P have
  nothing to go to. Acting on "the card that holds focus" would need a second handler and a key
  list that changes with focus, so the list view is worked with Tab and the buttons.
- Once the window is scrolled, the side-by-side page pane is about a header's height shorter
  than it could be: its height is measured once under the header (`--page-top`), not followed
  as the header scrolls away. Accepted, not built.
- The instructor's preview (`GET /jobs/{id}/view`, `routes.jobs.student_page`) is the bare
  student file, with nothing of the app around it, and it carries nothing that is not in the
  file. The way back to the page tools is the browser's Back button and the job page ("Fix
  something on a page").
- A picture of an item or of a region cut on request (`/jobs/{id}/regions/{element}.png`,
  `/jobs/{id}/pages/{n}/region.png`) is not cut on a phone: it is shown whole in the same
  focusable, named box that scrolls sideways as a crop (`templates/_crop.html`
  `region_image`), at most one and a half times the column wide, so a heading is in view
  whole and its words are large enough to read (at the picture's own size, three pixels a
  point, a heading ran off the screen). Its tag carries a width and height worked out before it is cut
  (`compare.region_pixels`, `routes.edits.region_crop_pixels`) so the page does not move while
  it loads. A heading's and a table's edges move to whole lines when the picture is cut, so
  its height is a little more than the picture's own (a band's picture was 154 px high where
  188 was given): the page then moves by that difference once.

**Describe it in words** (T3-16; `web.review.describe_in_words`, `templates/_describe.html`).
An item shown as an image (an equation or table kept as the original, a page or handwriting
kept as an image; `web.review.can_describe`) has a folded "Describe it in words" box, in both
views. The text becomes the image's alt text in the student file instead of the PDF's own
text (marked not checked) or the fixed words ("Equation not converted"). It is cleaned and
checked exactly like a figure's alt text (invisible format characters out, whitespace
collapsed, `validate.check_alt`: length, no "image of", no file name, no address or markup, not a
placeholder) and escaped where it is written; a refusal comes back on the same item with the
text kept. Describing an item that waits for a decision keeps it as an image (it is the
decision); an empty box takes the description away; accepting or editing the item converts it
and drops the description. The page is still marked "Not converted" (it is an image, not
text), and a described image is no longer counted as one "that screen readers cannot read"
(`job_page.shown_as_image`). The description is `Fix.described`, in the snapshot Undo puts
back. For a group of kept pages each page has its own box.

**Notices that name their place** (T3-7; `web/notice_places.py`). A notice stays a code, a page
and an element id; what it is about is worked out again from the result when a page is shown,
for the owner only: the text of each link in the paragraph that says nothing on its own
("click here": `text_pass.unclear_link_text`, the rule that made the notice), a figure or table
by its name in the review ("Figure 1"), a paragraph by its first words. The job page's
"Not handled" and "Worth a look" lines say it ("The link text: “here”.") and link to **See it
on the page**. On the review screen the notices are listed with the optional items (after the
fixes with notes; the count includes them), each line a link to its place: a figure's or
table's own panel, or the **panel of a notice about text** (`?note=<code>:<element id>`): the
sentence, the link text, the words around it and **Change the words** (the page tools below).
The paragraph is marked on the page image like an optional item (a dashed "Note" frame in
`marks.css`, laid out apart from the fixes' marks and under them, so a paragraph never takes a
click from an equation inside it). A notice that is a decision of its own (a table or a page kept
as an image) stays in the queue, not in the optional items, and a whole-document notice (the
language) stays on the job page. The list view has the same lines under "Notes on links, text
and figures".

**The page tools** (T3-5, T3-16; `web/page_edits.py`, `routes/edits.py`,
`templates/_page_tools.html`). Under the optional items, a folded "Change page N" (open after
an edit or an error, and when `tools=1`) with, in this order:

- *Change the words, make a line a heading, set a paragraph apart, or leave it out.* Every paragraph, list item and heading of the
  page by its first words, each a link that opens it. The box holds the words as they read, an
  inline equation as "[equation 3]" (the review's own number for it): the mark the tool keeps in
  the stored text cannot be typed, so it is named and put back when the text is saved. Every
  equation must stay exactly once, and the tool's own marks ⟦ ⟧ are refused (an equation is
  changed in its own decision). The text is cleaned like alt text (controls, NUL and invisible
  format characters out, whitespace collapsed; program code keeps its lines and indentation),
  at most 6,000 characters, and written escaped like all text. A link, a color or a raised or
  lowered run stays on the words that did not change (`page_edits.remap_spans`, a character
  diff); one whose words changed is dropped and the notice says how many links were taken off; a
  glossary term stays a term only while its words are unchanged. A heading's words change in its
  fix (`HeadingFix.text`) and its element. *Make it a heading, at level N* (paragraphs only, not
  program code or a glossary entry, one line of at most 300 characters): the levels that keep
  their place in the outline are named (`heading_levels_that_fit`) and another is refused as for
  any heading; the element becomes a heading with a fix the reviewer made (`edited`), so
  "Make plain text" and Undo take it back, and later headings are repaired in the outline as
  always (the notice says how many moved). *Make it a sidebar* and *Make it a quotation* (the
  same `edit/{element}` route, `action=role`, `role=aside|quote`; `page_edits.set_role`) set
  `Element.role` on a plain paragraph; on a paragraph that has a role the buttons read *Not a
  sidebar* / *Not a quotation* (`role=` empty) and the card says in words which it is. They are
  offered only where the student page writes a role (`page_edits.role_blocked`): not on a list
  item, a heading, program code, a glossary entry or a footnote, and the route refuses those with
  the same words. The change is one `ReviewEdit` (`set_role`, an Undo snapshot of the element,
  counted among the changes to pages), the page's HTML is made again when asked for, and it then
  has the paragraph in its `<aside aria-label="Sidebar">` (numbered when the page has several) or `<blockquote>`, neighbors of one
  role in one wrapper. There is no keyboard shortcut for it: the list of keys on the review
  screen (N, P, A, E) is for decisions, and "Make it a heading" has none either. A paragraph made
  a heading loses its role.
  *Leave it out of the student file* (`action=leave_out`, `page_edits.leave_out_block`; the same
  route) takes one paragraph or list item of plain words out of the student file: a running head
  or stamp that got into the body, a printer's mark, a line a scan repeated, text the tool cannot
  tell from content. It is a page left out at the size of one element
  (`DocumentResult.left_out_blocks`, `LeftOutBlock`, stored in the result's JSON like
  `omitted`, so no migration): the element, its fixes and its own notices move out of
  `result.elements`, which is the one place every writer, count and decision reads, so the page,
  Word, EPUB, Listen, the LMS packages and the job page's counts follow with no filter of their
  own. Nothing is deleted. The page's card keeps it in the list of lines as "Paragraph, left out
  of the student file" with **Put it back** (`action=put_back`, `page_edits.put_back_block`,
  which returns the element, its fixes and notices; its reading order was kept in `order`).
  The honesty rule is the left-out page's: the student file's note counts them ("One paragraph
  or list item on page 3 of the original PDF was left out of this file.", the same sentence and
  anchor as for pages, `checked_words.left_out_sentence`, also in a combined document), so the
  job is "Ready", not "Ready to post", while any is out (`CheckedSummary.all_found_converted`,
  as for a page); the job page lists the notice `block_omitted` (one per page, with the count);
  the record's row says "Left a paragraph out of the student file" with the words taken out
  (`record._left_out_words`, up to 400 characters), by whom and when, and its not-checked list
  says how many were left out. Refused (`page_edits.left_out_blocked`, each with a sentence): a
  heading (the outline would change: it is made plain text first, in its own decision), an
  equation, a figure or a table (each has its own decision), a block an open decision points at,
  a footnote (the mark above it links to it), a block another element links or cross-refers to
  (it would dangle), a paragraph that holds an inline equation (the equation has its own
  decision; a left-out page lets its decisions go with it, and for one paragraph that was judged
  too easy to bury), and the last paragraph of the document. One `ReviewEdit` each
  (`leave_out_block`, `restore_block`; an Undo snapshot with the element and the lists;
  counted among the changes to pages; outcome "removed"), stale only when the item itself
  changed (`ITEM_ACTIONS`). A document converted again carries it over like a role
  (`carry_edits`, kind `block_left_out`): the paragraph that says the same words is left out
  again, only where the new file would allow it (an open decision, a link or an equation there
  refuses it); a paragraph put back is not carried, and one not made again is listed as
  "paragraph you left out". No keyboard shortcut.
  *Split it into separate parts* (`action=split`, `page_edits.split_block`; the same route, a
  labeled box `lines`, button "Split it"; O-030, O-035). For options or list items that run
  together in one paragraph or list item. The box holds the block's words with a line break
  before each later label found (`page_edits.proposed_lines`: the next label of the first one's
  form in order, "(A) ... (B) ...", "a. ... b. ..."), or as one line when none is found; the
  reviewer moves, adds or takes out breaks. Only breaks can change: every word stays in its
  order, or the route refuses it and says to use "Save the words" first. Each line becomes an
  element of the same kind, in order right after the first: the first part keeps the element's
  id, fix and notices, the others take the next free `p{page}-e{n}` of the page and the same box,
  size, language and role (the page's marks for them overlap), and a list item's later parts take
  their leading label as their marker, else the item's own. A link, color or raised run stays on
  its words; one across a break is dropped and the notice names how many links. Layout's reason
  `option_labels` is taken off every part, and the text decision it raised on the block, if still
  open, is the reviewer's own now (status "edited", `reviewed`), since they cut the text where it
  needed cutting. Refused (`page_edits.split_blocked`, each with a sentence): anything but a
  paragraph or list item, program code, a glossary entry, right-to-left text, a block that holds an
  inline equation, a footnote, a block another element links to, and a block a decision of
  another kind waits on. It moves the reading order of what follows, so it is written like the
  page operations that do (one `ReviewEdit` `split_block` with an Undo snapshot of the block and
  the order, counted among the changes to pages; stale after any write since the page was drawn).
  The record names it by the words the block had. A document converted again carries it over
  (`carry_edits._carry_split`, kind `block_split`): the block that says the same words before the
  split, when exactly one does, is split at the same lines; an undone split is not carried, and one
  whose parts were changed since, or with no single matching block, is listed as "paragraph you
  split into parts". No keyboard shortcut. Not built: text decisions on any other kind of text
  than right-to-left order and options run together (no other kind has a producer, and nothing
  measured needs one); the reorder of right-to-left text (held, SW54b); and a cut that reorders
  words. Options set in two columns whose lines interleave ("(a) one two (b) three four five six"
  with "five six" the end of the first) are cut at the labels, which gives the wrong words, so the
  reviewer puts the words in order with "Save the words" and then splits.
- *In words* (WS19.7). An equation's card gives the sentence around it from the PDF's text with
  the proposal read aloud in its place (the sentence before and after for one on its own line),
  and both readings, as speech and as LaTeX, where the page reader and the crop read it differently; a
  figure's card gives the sentence that refers to it by number ("Figure 2"), after the caption it
  already shows. Where the only evidence is the page's picture (a page whose content did not
  come from a text layer, a page kept as an image, an equation with no text from the PDF and no
  sentence, a figure with no caption and no reference) the card says "This can only be checked
  against the page image." (`SplitBuilder.evidence`).
- *Add something the tool missed.* Step 1 is a plain GET form: a picture or an equation on its
  own line, and the region as four numbers from 0 to 100 (left and right across the page, top
  and bottom down it), or by two lines: "Starts after line" and "Ends before line", two selects
  filled from the page's paragraphs, list items and headings in reading order, every one of
  them however dense the page (each option is its number from the top of the page and the
  line's first words, so typing a line's number in the list goes to it; "the top of the page"
  and "the bottom of the page" are the ends; no
  view of the image, no JavaScript). The server writes the box the lines make into the four
  numbers (`page_edits.region_between`: below the first line, above the second, as wide as the
  page's text margins, rounded outward), so step 2 and the add route are the same for both; when
  lines are chosen they win over the four numbers, which the form says. Step 2 shows the region cut out (`pages/{n}/region.png`, the same crop
  the file will carry, at 200 dpi with 2 pt of page round it) with **Add the picture** (alt text,
  checked like any alt text before anything is cut) or **Read it as an equation**. A picture is
  a new figure element in the reading order (placed after the last element above it in its
  column, `reading_order_slot`) with a fix the reviewer made and its crop stored. An equation is
  read by the equation step (`reread.read_equation`: the crop, the text the PDF has under it
  read in the render child, the neighboring text as context, the course notation in force); the
  answer is **always a required decision**, also when the model was confident, and a read that
  failed waits too. Added elements have ids `p3-x1`; at most 30 per document. Only equations on
  their own line can be marked (an equation inside a line of text would need the paragraph
  rewritten).
- *Leave this page out.* A blank page or a cover moves, with its elements, fixes and notices,
  into `DocumentResult.omitted` (`OmittedPage`): nothing downstream sees them (the queue, the
  counts, the student file), the file says "Page 1 of the original PDF was left out of this
  file." in its note, links to elements on it are taken off at render, and the job page lists the
  notice `page_omitted`. A page that was kept whole as an image comes off `image_only_pages` while it is out (a job whose only such pages were left out no longer has the "Pages kept as pictures" note). The last page left cannot be left out. **Put page N back** moves it all
  home; Undo does the same.

Every one of these is a write like a decision: the job row is locked, the stored result changed,
a `ReviewEdit` stored, `jobs.html_stale` set (the HTML is made again when asked for), the review
version counted, and a form from an out-of-date tab refused. Undo puts a structural edit back
exactly: its `ReviewEdit.before` holds a snapshot of the elements, fixes, reading order, omitted
pages and notices it touched (`page_edits.capture`, `restore`), and an undone addition drops its
crop. The list view has a "Change the text, add what was missed, leave a page out" section with
one link to each page's tools.

*What the model costs here.* Marking an equation and reading a table cell are the only
review actions that call a model. Each reserves its worst-case cost first against the day's cap
and against the job's own caps (the whole job, the conversion's spend included;
`reread.ReadBudget`, one conditional UPDATE on the job's row), is limited to 20 a person in 10
minutes (`abuse.RULES["reread"]`) and to one at a time for each person, and is made with no
transaction open (it takes seconds). A refusal (a cap, the model not answering) is a sentence on
the same page with the form kept ("type it yourself"), never an error page; the money of a read
whose write was then refused as stale is spent.

#### Notes from the text-layer check (`layer` notes)

`pipeline/page_reader_layer_check.py` (docs/page-reader.md, "The text-layer check") compares the
reader's words with the PDF's own text at $0 and leaves a note of kind `layer` where it put a
word back (other stretches it cannot settle are only counted). Those notes are the reviewer's:
the split view shows them on
the page's card under "Checked against the page's own text" (`web.reading_chips.layer_notes`,
`PageView.layers`), and they are never written in the student's file
(`inline_text.STUDENT_NOTE_KINDS` is the `look` kind only): they are for checking the
reading against the PDF, not part of the page. The job page says how many pages have one (notice
`layer_words_noted`, optional, never a decision, derived from the stored result by
`notices.from_layer_notes`, so a job converted before the notice shows it too). The note prints
the words put back with powers and subscripts as plain `x^2` and never as LaTeX.

### The list view (`/jobs/{id}/review/list`)

Every fix of the document, grouped by kind, as the review screen was before the split
view. Its forms send `view=list`, so a decision there comes back to the list's next card.
The first decision comes first: the file name and page count, one line of what is left, then
"Needs your decision". The sections of the page, the kind and page filter and the accept-many
links are one folded disclosure at the top of that section ("Sections, filter and accepting many
at once"; open while a filter is in use; "Review at scale" below). With more than one decision
in a kind each is a compact row and the first is open.

**Parts.** The list is one sequence (decisions by kind, optional items and their notes, "Your
decisions", "Accepted automatically", the page links) cut into views of 25 cards
(`routes/review.py` `PART_CARDS`; a heading group counts as its copies, a note or page link as a
fifth). A view is about 130 KB and 4,100 DOM nodes on a document of 300 items (it was 1.3 MB and
40,000 nodes). The links are plain GETs: `?part=N` and "Previous part", "Next part" and "Skip to the
next part of the list" (the filter is kept), and `?at=<id>` shows the view that holds an item
(`item-<id>`), a heading group (`group-card-<key>`) or a section (`optional-checks`, `decided`,
`accepted`, `group-<kind>`): every redirect after a decision, the notices, the job page and the
review screen link that way, so a link lands on the item. The line "Showing items 26 to 50 of 305.
Part 2 of 13." says which items the view shows; the counts in the headings and the sections' summary
lines stay whole-document counts. The order of the items and of the tab stops inside a view does not
change. Crop pictures carry their width and height (read from the PNG) and `loading="lazy"`, and sit
in folded rows, so a picture is asked for only when its row is open and on screen. Every bulk action
works on the whole document, not on the view (below).

**Order.** Only meaning-level problems ask for a decision, so the page has three sections:

1. **Needs your decision (N)**: grouped by kind (equations, figures, tables, headings, text),
   and inside each kind the higher risk band first, then page and reading order (the bands are
   below). Each holds the fixes still waiting (needs review, failed and not converted alike).
   N counts decisions: a group of repeated headings is one.
2. **Optional items (M)**: fixes accepted automatically with a note (`Fix.review ==
   "optional"`: a bold subscript, a double-struck R the PDF cannot show, a heading with
   weak evidence, a long alt text), folded into a `<details>`. Each item's summary line is
   its note in plain English (`web/messages.py`); unfolding it shows the full card, which
   can still be edited or rejected. Nothing here counts toward "done".
3. **Your decisions** and **Accepted automatically**: everything else, folded, what the
   reviewer decided apart from what was accepted for them (UX review MF14). Each folded
   summary line names its item: "Heading 2 “Displacement Problems”, page 1: Accepted
   automatically", an equation shown small.

A table of contents at the top links to each section and kind group with its counts.
Every fix is numbered within its kind in reading order ("Equation 3"), so a number stays
the same while the list reorders. Tables carry the number their captions print instead
("Table 4", `web.review.item_labels`) when every table has a "Table N" caption of its own,
so a table the detector missed does not make the card titled "Table 3" show the caption
"Table 4"; otherwise all keep their ordinals, so no two names clash.

**Heading groups.** (Stored results only: since 2026-12-05 the heading step makes no group and no
required decision, ADR 0012; a stored result keeps its groups and this card.) Repeated headings with weak evidence (the same label and style two or
more times, `pipeline/heading_step.py`) share a `Fix.group_key` and are one card: "“Teacher
Support” appears 11 times as a bold line in the body text size. Keep them as headings at
level 3, or make them bold text?", with **Apply to all 11** (accept each at its proposed
level), **Make all 11 bold text** (reject each: the output writes `<p><strong>`) and a
level select with **Set the level for all 11**. The buttons' accessible names include the
label ("Apply to all 11 headings “Teacher Support” at level 3"). The group's own cards
are folded inside it ("Decide them one by one"), for the odd one out; once one is decided
the reviewer lands back on the card, which asks about the rest ("2 still waiting") with
their cards unfolded (also whenever one of them has an error, so the error summary link
reaches the field). Apply to all leaves out a heading whose
level the output would move (it says how many); one level for all is refused as a whole,
with nothing saved, if the output would move it for any of them. Each changed heading gets
its own `ReviewEdit`, the HTML is re-rendered once, and the reviewer lands on the next
decision. A group decision posts to the same route as a single one, with the group key
(`hg-` + the first member's element id) in place of the element id.

**Pages kept as images.** The pages (or the handwriting on typed pages) kept as images
for one reason are one card in "Figures", like the review screen's: which pages, what
students get, **Keep as image** and the hint; once kept,
"Kept as images, marked “Not converted”." It posts to the same route with its group key
(`pg-` + the first page image's element id); only "reject" (keep) is accepted. Each page
is named by its page ("Page 2", "Handwriting on page 3"), not counted among the figures:
the list has its own section, "Pages kept as images". After the decision each page's
card under "Your decisions" says what it is now ("Kept as an image, marked “Not
converted”") and has no form: no alt text and no Decorative, which would take the
"Not converted" mark, or the page, from students. `web.review.apply_review` refuses
anything but keep for such a fix (422, "there is nothing else to choose for it"); Undo
the last decision still works.

**One fix.** Each card shows:

- the status in words ("Needs your decision", "Not converted (error)"; the colored border
  only repeats it) and the confidence as a word and a number, "Low (45%)" (High from
  85%, the default auto-accept bar; Medium from 60%);
- why it is here: each failed check and `Fix.reason` as a sentence from
  `web/messages.py`, its severity in words ("Must be fixed", "Worth a look"), and the
  raw code as a small secondary line for bug reports;
- for equations and figures, the original crop; for equations, the proposed MathML
  (re-serialised from an allowlisted tree by `web/mathml.py`, never pasted as a string)
  in a box that scrolls sideways when the equation is wide (a named tab stop, so it can
  be scrolled from the keyboard), the speech text and an editable LaTeX box; for figures,
  the proposed alt text, the caption, an alt text box with the 150-character guideline
  and the current count written out (no JavaScript), and a "decorative" box; for
  headings, the text and a level select;
- "Save edit", "Accept" (only when the proposal passed every error-level check) and
  the "Reject" button named for what it does, as on the review screen, each with an
  accessible name that includes the fix ("Keep without a description (figure 2)").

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
call it. The lazy render of a stale page (`routes.jobs.current_file`, also the one a new release
causes) writes the stamp from the job and does not count, so the first view of a job, whose file
the pipeline wrote with no job to name, moves nothing. The counter is separate from
`result_version`, which stays what the review forms read; the draft confirm reads this one.

A decision is one transaction: lock the job row, refuse a form from an out-of-date page
(the stale-tab guard above), apply the decision (`web/review.py`), clean and check edits
the way model output is (LaTeX through `web.edit_check`, the equation step's own checks
against the PDF included; alt text through `validate.clean_alt`, then `check_alt`), store
a `ReviewEdit` (its `after` snapshot also records the review version the write made, so
Undo can find the write's edits), set the fix status (`accepted`, `edited`, `rejected`)
and `Fix.reviewed` in `result_json`, mark the HTML file out of date (`jobs.html_stale`)
and count the write (`jobs.result_version`). The file is made again with
`pipeline.assemble.render_html`, and its static checks re-run (`result_json.html_checks`,
listed on the job page), when somebody asks for it: download, view, the Canvas version or
the job page. Every route that hands out a file or a word about it goes through one door,
`routes.jobs.current_file`: it asks whether this person may take the file (its state, its open
decisions, their role), makes the file again if it is out of date, asks again, and reads the
bytes, the name, the banner and the draft question from that same row. The render runs with no
lock held, and the file is stored only if nothing it was made from changed meanwhile (the
status, the attempt, `result_version` and `output_version` unchanged); otherwise it is made
again from the newer row. The third and last try holds the row's lock, so it always ends with
the current file, and a slow render makes a review click wait only then. A zip asks for each
document in the same way, and leaves out one that stopped being ready while the others were
made. A class link's copy is made under the row's lock (`routes.jobs.current_html`). A run of
clicks therefore costs one render, not one each, and the figure images in it are kept per crop (`pipeline.figure_images`, 15 minutes,
64 MB); measured on a 12-page document with 52 crops, a click went from 210 ms of CPU to
58 ms (`scripts/bench_runtime.py review`). The student note's date is the day of the last
decision, not of the render. A page made by an older renderer is out of date in the same
way: the page carries the render version in its head (`<meta name="readablestem-render">`,
`pipeline.assemble.RENDER_VERSION`, raised with any change to the sheet, the markup, the
student words or the speech rules), and `current_file` makes a stored page with none or an
older one again from the stored result, once, so a fix reaches documents converted before
it. The stored elements and decisions are not touched, with one exception: a figure stored
as decoration without evidence (a result from before WS6.4) becomes the required decision
it would be today (`decoration.settle`, docs/output.md "Decoration"), since its page now
says "Figure not described". Accepting a decorative figure, or saving one with
"Decorative" checked, stores the reviewer as its evidence (`FigureFix.decoration` `person`).
A failed check
re-shows the page (422) with the reviewer's input as typed and an error summary linked to
the field; nothing is saved.

- **Accept by a reviewer.** It keeps the status `accepted` (the proposal is used as it
  is) and sets `Fix.reviewed`, so the job page counts it under "Reviewed by you", not
  "Accepted automatically", the card says "Accepted by you" and the output's About
  section says "accepted by a reviewer". `reviewed` defaults to false, so results
  stored before it existed still load (their edited and rejected fixes still count as
  reviewed).
- **Cleaning.** A reviewer who pastes `$v_f = v_0 + at$` gets `v_f = v_0 + at`, and
  `50% of g` is stored as `50\% of g` (a bare `%` would make the converter drop the rest
  of the line). Alt text loses invisible format characters (bidi controls, zero-width
  spaces), so what is stored is exactly what `check_alt` judged.
- **Heading levels.** Only `1` to `6` (ASCII digits; `²` used to be a 500). The output
  never skips a level (`assemble.Outline`, see docs/output.md "Headings"), so a level
  more than one below the heading before it would be stored as one level and shown as
  another. It is refused with the level it would be shown at and the levels that fit
  ("Choose a level from 1 to 3, or change the heading before it first"); the form's
  hint says the same before saving. The first heading may take any level. Rejecting or
  changing a heading can move later ones (the children of a rejected heading move up
  together), so Accept, as well as Save edit, refuses a proposed level the output would
  move, and the card has no Accept button for it. The card shows the level the document
  writes ("In the document: level 2."; for a rejected heading, "If accepted, it would be
  level 2.") and its select offers that level. A decision that moves other headings says
  which ("Heading 3 is now shown at a different level."). Stored levels are not
  rewritten: restoring a rejected heading puts its children back where they were.
  `web.review.heading_places` is the one pass that gives every heading's written level;
  a test checks it against the assembler's output for every outline of up to four
  headings.

After a decision on the list view the browser is redirected (303) to
`/jobs/{id}/review/list?at=item-<id>#item-<id>` of the next fix still waiting, after this one in review
order and wrapping round to the first, or to `#review-progress` when none are left. A one-time notice there links back to the fix
that changed ("Equation 1 on page 1: Accepted."), which is unfolded so the link works.
The landing item has `tabindex="-1"`, so the next Tab reaches that link.

**No unconditional bulk accept** (removed 2026-10-09). The list view used to offer "Accept
every equation proposal at or above X%" and "Accept all N remaining headings". Both took
proposals that need a decision without anyone opening them, and under the review tiers
("meaning-level only") every decision asked for could change what a student reads. A POST with
a kind (`equations`, `figures`, `tables`, `headings`) in place of the element id is still a 404
and changes nothing. Two bulk actions exist, each limited to items no check found fault with
and each shown before it is done: **Accept all clean tables** (T3-11, `POST
/jobs/{id}/tables/accept-clean`, "Rough edges" under the table card) and the two below.

#### Review at scale (`web/bulk_accept.py`, `routes/bulk.py`)

The measured load is about 1.8 decisions per page (the 15 held-out sections; `/limits`), so a
500-page source in five parts would ask for about 900 single decisions, and one
100-page document for about 180. Two kinds of decision wait only
because the model was not sure enough to accept them itself:

- **Accept equations that passed every check**: equations still undecided
  (`needs_review`) with a usable proposal, no failed check of any kind, no reason code, and on
  their own (not in a group);
- **Accept figures with generated alt text**: figures in the same state with a
  non-empty alt text that are not marked decorative.

Nothing else is touched: a fix with a failed check (even a warning), a flagged one, an item
already decided, a repeated-heading group, a page kept as an image, a table or a heading is left
for the reviewer.

*Where.* Links (with the count) at the top of "Needs your decision" in the list view and under
"All items as a list" on the review screen, only while there is something to accept. A link
opens `GET /jobs/{id}/accept/{equations|figures}`: the count, a sentence saying what is and is
not included, the list (each item's label, page, the original crop beside the proposal as the card shows
it, a checkbox ticked by default, and a link to decide it on its own), the **Accept the ticked equations**
button and **Cancel**. The form posts the ticked ids (`ids`) and every id listed (`shown`): none ticked
accepts none, and the items left unticked come back unticked (`?out=`) when the next page of the list
opens; a form without `shown` (an older page) accepts every id it sends, as before. Nothing is
written by looking. The button is at the top of the list and at the bottom, so it is on screen when the page
opens (at 1,280 and at 430 px, measured: 372 and 457 px from the top where it was 7,587 and 11,704 px down
with 31 equations). The list is paged, `bulk_accept.PAGE_SIZE` (20) items a page, with Previous page and Next
page links under it (`?page=`); a page of 20 is about 5,600 px tall at 1,280 px and 7,600 at 430. The crops load
lazily and carry their width and height, so the page does not jump.

*What the button accepts.* Exactly the items listed on the page it is on, and the count in the button is the
number listed: the form carries the review version and the element ids of the page (`ids`), and only those that
are still candidates are accepted (`accept_all(..., only=ids)`). Nothing on another page is accepted: a person
who has not seen an item has not been asked about it. After a page the person returns to the list (the first page
of what is left, with the notice "Accepted 20 equations ... 41 more are listed below. Undo is on the review
screen."); with nothing left the landing is as before. A form with no `ids` (a script) accepts every candidate,
as the page did before it was paged; the version check still refuses a document that changed.

*One scale for the crops (F-067).* Every crop on the review screens (the list card, the split card's figure, the
kept-image card and this list) goes through one macro (`templates/_crop.html`, `crop_image`) that shows it at the
size its element has in the page, from `element.bbox` and not from the file: 1.5 CSS px a PDF point
(`routes/review.CROP_PX_PER_PT`, the box grown by the 2 pt the crop was cut with), with the file's proportions for the
height, so crops of one page share one scale whatever resolution they were cut at, and none is shrunk to fit or
stretched (a tall figure was drawn 2.56 times too wide for its height by a `max-height` rule). A crop wider than its
column scrolls inside its own box (`.crop-scroll`): a named group that takes focus (`tabindex="0"`) only while it
scrolls (`app.js`), a line under it ("Wider than the screen: scroll sideways to see all of it.") and a shadow on its
right edge while more is out of view; the page never scrolls sideways. Without `app.js` every box is a tab stop.

*The decision.* `POST /jobs/{id}/accept/{kind}` is CSRF-checked and owner-only like every review
route, and goes through the same path as a clean-tables accept (`routes/edits.write_review`):
lock the job, apply an ordinary Accept to each item (`web.review.apply_review`, so every rule of
a single accept holds), one `ReviewEdit` per item with the kind under `bulk` in its record (the review record says "Accepted, together with the other equations whose checks passed, in one action"), one write
(`result_version` + 1), one re-render, the usage event `decision_made` with `kind=group`. The
form must carry the review version the list was drawn at (a blank one is refused like a stale
one): a document changed since (another tab, an
Undo) is refused with a 409 and nothing is accepted, so exactly what was listed is what is
accepted. With nothing left to accept the answer is a notice and no write. The notice names the
count ("Accepted 12 equations whose checks passed. Undo takes them all back in one step.").

*Undo.* All the fixes are one write, so the notice's Undo ("Undo the last decision" in the list
view, **Undo** on the review screen) puts every one back to undecided in one step, from the
`before` snapshots the write stored (`web.review.undo_last`), as it does for a heading group.

*At least two (F-068).* A kind is offered only when `MIN_OFFERED` (2) items qualify; one item
is decided on its own card, so the page no longer says "Accept many figures (1)".

*Bands.* Nothing asked in band 1 to 3 (`core.triage.risk_rank`) is accepted in bulk, equations, figures and
"Accept the clean tables" alike (`review.asked_in_a_high_band`, read by `bulk_accept.is_bulk_candidate` and
`review.is_clean_table`). A reading made again (`page_edits.read_again`) keeps the band of the failure it replaced
and can pass every check, so the checks alone did not keep it out. Over the 51 corpus documents that replay at
$0, the rule offered 19 items (12 equations, 7 figures), every one of band 4, none stamped lower, none in a group,
and no clean table. A page-level card does not exist on this version (WS21.8): the page kept as an image is a
group and a kept image, which the rule already leaves out.

*Identical items (WS8.1) are not built.* The plan asked for one decision on open equations and
figures of one document with a byte-equal crop and an equal proposal. The measure came first
(rule 12): the tracked fixtures hold no such group, the replayed corpus cannot be converted
from its recording on this tree (the model answers are not in it), and the recorded real-world
development runs (dev, dev2, fresh, fresh2, fresh3) repeat an equation or figure picture's
answer key in 513 of about 417,000 answers (0.12%), an upper bound that also counts
retries and repeats across documents. Near zero, so nothing was built.

*Filter.* A plain GET form ("Show only some decisions", shown when more than one decision is
waiting): **Kind** (a select of the kinds that still have decisions, with their counts) and
**Page** (a number from 1 to the page count). `?kind=figures&page=2` keeps the decisions of
that kind on that page; a repeated-heading group and a group of pages kept as images match
every page they are on. The form returns to `#filter-result`, a `role="status"` line that takes
focus ("Showing 4 of 11 decisions: figures on page 2." or "No decision matches: ..."), with a
"Show all decisions" link. A decision made in the filtered list comes back to the same filtered
list (hidden `flt` field; `routes/review.keep_filter`). "Accept all N clean tables" is not
filtered: with a filter on, its note says it covers all N. A kind that is not one of the list's groups and a page outside the
document are ignored (the list is shown whole). Filtering only hides cards; it decides nothing,
and the accept-many actions always list everything that qualifies.

*Report this item.* Each card, on both screens, ends with "Report this item"
(`templates/_report_item.html`, `web/report_item.py`). It is a link to the short in-app form
`/jobs/{id}/report?item=<id>` (below); only the two ids are in the address. The form is also
where the stopped job's "Tell us about it" line goes (`templates/_job_body.html`); the mail
address stays printed beside it as text.

*Problem reports to the operator (SW25).* `web/routes/reports.py`, `web/reports.py`, the
`reports` table (migration `e4b7a1c9d352`).

| Route | Who | What it does |
|---|---|---|
| GET `/jobs/{id}/report?item=` | owner, or a person shared with at Review | The form: what is stored, who reads it, how long it is kept, a textarea of at most 1,000 characters (optional), "Send report". Works without script; a failed send is 422 with the error summary and focus on it |
| POST `/jobs/{id}/report` | the same | Stores one row (CSRF, one-submit rule, `report` limit: 5 per 10 minutes per account), then 303 back to the item or the document with a confirmation and a reference number |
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

*Accessibility.* Every control is a native link, button, select or number field with a visible
label; the preview list is an ordered list whose equations scroll in a focusable named group; the
filter result and the notice after an accept are `role="status"`; borders and fills use the
existing colors with real borders, so forced-colors mode shows them; nothing animates.

**Job page.** "Need your decision" counts the decisions still waiting (a heading group
once; failed and not-converted items too, since each needs a decision) and is broken down
by kind, each linking to the first decision of that kind on the review screen
(`?item=<key>`; "3 need your decision: 1 equation, 1 figure, 1 group of repeated
headings."). "Optional items (accepted; nothing to do)" counts the notes
nobody has opened; they never count toward done. When some of them are the second
automated check's, the label says so: "Optional items (accepted; nothing required, 1
worth a look)". The summary also counts
list items, gives the model cost of the whole job (`Job.cost_usd`: every attempt,
including one interrupted before it stored a result) and lists the static checks of the
HTML file that did not pass, each as a sentence from `web/messages.py` with its code
("All 11 structure checks passed" otherwise). An incomplete or failed job's state ("Job states":
a stop with its reason, or a finished job's gap notes, "Stopped early" or "Pages kept as
pictures") is the page title and the status box (once; the section under it, "What you can
do", has the retry or the safe ways on), and a finished but incomplete job gets a note at
the top of its results.

**Messages.** `web/messages.py` maps every `(Check.name, Check.code)` pair and every
`Fix.reason` the pipeline can emit to one plain sentence that says what is wrong and
what to look at. `tests/test_web_review_messages.py` collects the codes from the
pipeline's source with `ast` (not from a hand-kept list), so a new code fails the test
until it has a sentence, and a sentence whose code no longer exists fails it too. An
unknown code still gets a neutral sentence plus the code.

**Narrow screens.** Long file names, codes and document text wrap
(`overflow-wrap: anywhere` on headings, ledes, summaries, error text, table row headers
and the review cards; `break-word` everywhere else), so no page scrolls sideways at 320
CSS px. A table wider than the screen scrolls inside its own `.table-scroll` box, which
is `position: relative` so the visually hidden button text in it cannot widen the page.

#### Symbols in handwritten equations (`web/inventory.py`, `routes/inventory.py`, H11)

A writer's notation is consistent, so a letter misread once is usually misread everywhere: an `x`
read as `X`, a `p` read as `\rho`. The Symbols screen shows that pattern and fixes it at once. It is
linked as "Symbols in the handwritten equations" under "All items as a list" on the review screen
and in the list view, only while the document has handwritten equations.

*What it lists.* Every equation item read from an image page (`IMAGE_PAGE_REASON`) that has a
proposal, except on a page measured as a scan (`PageType.kind` `scan_*`: printed, not handwritten).
Typed documents are not listed: their letters come from the PDF's text layer, not from a reading, so
there is nothing to re-letter. Math inside a paragraph read from a page image is part of that
paragraph's text and is not listed. A symbol is found in the proposal's LaTeX by token: a letter, a
Greek or similar command, and the digits and bars that can be taken for a letter (`1`, `0`, `2`, `5`,
`6`, `9`, `|`). Words inside `\text{}` and similar commands are not symbols. Families
(`inventory.FAMILIES`) are the look-alikes: x X × χ, p P ρ, l 1 I | ℓ, z Z 2 ζ, u U μ, v V ν, w W ω,
o O 0, s S 5 σ, and so on; families with more than one symbol read come first, then the rest, then
"Other symbols". Each symbol has its name in words ("small x", "capital X", "Greek rho"), how often
it was read and in how many equations, and a list of every place under a fold: the equation's small
picture, a link to its card, the LaTeX with the symbol marked, and "the 2nd one in it" when it
stands more than once. Places in equations already decided are listed as "Decided: stays." Under each
symbol's select a line says where the change lands ("Changes: Equation 1 (page 1), Equation 2 (page 1, 2
times)") before the list is opened. With no handwritten equation the screen says when it becomes useful
(handwritten and scanned pages are read when "Convert scanned or handwritten pages" is checked at upload) and
shows a small example that is not part of the document.

*The change.* One form per symbol: a select with the other symbols of its family (nothing chosen
beforehand; the server refuses anything else), a checkbox on each place, checked until it is unchecked (checked means "will change", so there is no
double negative), and "Change all ...", which waits for a replacement and at least one checked place (with
script: `aria-disabled`, and a status line that is a live region and says "3 of 3 places change to capital
X."; before a replacement is chosen, a visually hidden polite status (`data-symbol-count`) says
"4 of 5 places checked." when the count in the "Places (n of m checked)" summary changes, and is left
empty once a replacement is chosen, so the count is not said twice; without script the button is always
there and the server says what is missing). The form posts the checked
places (`include`, with `places=chosen`); `exclude` still works for a script. `POST /jobs/{id}/symbols` goes through `routes/edits.write_review`: the job
is locked, the review version must be the one the page was drawn at, and each equation still waiting
is edited the way an ordinary edit is checked (`web.edit_check`: the LaTeX must convert and must not
differ from the PDF's text where that changes the meaning). An equation that fails is left as it was
and counted in the notice; the others change. It is one write, one re-render, one `ReviewEdit` per
changed equation with action `relabel` and the mark `symbol_inventory` (from, to, how many), and one
Undo (the screen's own notice has the button; Undo from it returns to the screen).

*It never accepts.* A handwritten equation is a required decision (ADR 0007, point 12). The change
edits the proposal only: the status, `review` and `reviewed` stay, and the checks that made the item a
decision (`image_page.*`) are kept next to the new checks of the changed LaTeX. Each equation is still
looked at on its card. The record shows the write as one row ("Changed small x to capital X in 7
equations at once ... Each equation stayed waiting for a decision."), not one per equation.

*What it does not do.* It does not look at the pictures: the small picture is the whole equation, not
the symbol. It lists inline math in prose no more than the review does. Typed (text-layer)
equations are not part of it. Interface: the form is plain HTML (no script); the screen has
44 px targets for the select, the fold, the button, each link and each checkbox
label, a visible border in forced-colors mode, and the marked symbol is underlined, not only
colored. `tests/test_web_inventory.py` and `tests/test_web_inventory_browser.py` (keyboard only,
axe at 1440 and 390 px, 44 px at 320 px, forced-colors) cover it.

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
                                    private, no-store; marks.css: private, no-cache
                                    with an ETag)
                                   (/static/: public, max-age=31536000, immutable for
                                    hashed names and vendor/ files, public, max-age=3600
                                    with an ETag otherwise; /demo and /showcase/ pages:
                                    public, max-age=3600 with an ETag and 304s)
Strict-Transport-Security: max-age=31536000; includeSubDomains   (production only)
```

Three public pages (`/`, `/privacy`, `/limits`) are the exception to `no-store` for a visitor
who is signed out, has no flash message and no queued analytics events: they answer
`Cache-Control: public, no-cache` with an `ETag` (`cached_html` in `web/assets.py`, called
from `public_page` in `routes/pages.py`) and a 304 with no body for a matching
`If-None-Match`. Any other visitor, or a page that printed the CSRF token, gets the normal
`no-store` render. `/favicon.ico`, `/apple-touch-icon.png` and `/demo/source.pdf` answer 304 from the file's own
validators (`fixed_file`).

**Compression** (`CompressionMiddleware`, outermost): gzip for text types (HTML, CSS, JS, JSON,
XML, SVG) between 1 KB and 8 MiB with a known length, when the browser sends
`Accept-Encoding: gzip`; the answer carries `Vary: Accept-Encoding`, and an `ETag` becomes weak
(`W/`). Fonts, images, PDFs, downloads, streamed answers and pages that printed the CSRF token
are left alone (the BREACH rule in [security.md](security.md)). On the landing page: 19,195 to
5,408 bytes; `app.css` 108,117 to 23,542.

**Image sizes.** A stored crop is drawn with `width` and `height` read from the PNG header
(`routes/review.py` `_crop_sizes`, `inventory.Place.crop_size`), so the page does not move
when it loads. Images cut on request (region images, the job card's example) have no known
size until the render child makes them and are not sized.

`form-action` names Google's and Microsoft's sign-in hosts because the sign-in buttons
are forms whose answer redirects there, and browsers check `form-action` on that
redirect too.

Request bodies are capped at 1 MiB while they stream in (`RequestSizeLimitMiddleware`),
before any form is parsed: Starlette's multipart parser has no limit on file parts, and
CSRF can only be checked after parsing. The upload route is exempt because it enforces
its own `MAX_UPLOAD_MB` limit the same way.

Sign-in starts and callbacks, uploads and the cron route are rate limited per address (and
uploads per person) in memory (`web/abuse.py`; the numbers are in [security.md](security.md)).
The address is read from `X-Forwarded-For` counting `TRUSTED_PROXY_HOPS` entries from the
right; more entries than `TRUSTED_PROXY_HOPS + 1` logs `proxy_hops_unexpected` once (counts only). A person may have 30 documents waiting or running (10 for an account made by open sign-up) and 40 kept at once.

The converted document (`/view`, `/download`, `/demo`) gets its own policy instead:
`sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'`. It may carry
inline styles and data: images, and the sandbox stops it running scripts, submitting
forms or reading our cookies.

The app pages have no inline scripts, styles or event handlers (a test scans the
templates). htmx is vendored at `web/static/vendor/` (version, hashes and license in its
README) and configured to need no `eval`, inject no `<style>` and keep no history cache.
Static files are cached for a year under names that change with their content: pages ask
for `/static/app.<12 hex>.css` and `.js` (`web/assets.py`, `static_url`; the hash is the
file's SHA-256, read again only when the file changes), `vendor/` files carry their version
in the name, and anything else is kept for an hour and then checked with its ETag (304, no
body, when nothing changed). The demo (688 KB) and the showcase pages are the same for
everyone, so they carry an ETag (a hash of the body) and `max-age=3600` too (`assets.cached_html`; a visit the server counts, `/demo?hm_id=`, is
revalidated every time with `no-cache`, still a 304, so cached hits are not lost);
only pages of a signed-in person stay `no-store`. The math font is sent as
WOFF2 (392 KB, against 733 KB for the OpenType file kept beside it). Our own script, `web/static/app.js`, places error summary links (below), shows times in
the reader's time zone ("Times"), checks a chosen upload before it is sent ("Uploads and
limits"), shows the questions after a download, and adds the review screen's
enhancements (scrolling the page image to the selected mark, keyboard shortcuts that can be turned off,
drafts kept in the tab; see "Review screen"). The review screen's per-job geometry comes as
a stylesheet from our origin (`marks.css`, one per page), not as inline styles.

## Accessibility of the app itself

Server-rendered pages that work without JavaScript: htmx only polls the job status
and, separately, its list of steps (every 3 s, 204 while unchanged), and the documents
list while something converts (every 5 s, focus kept; see "My documents"). The status
box is a polite live region that changes per step, not per element; the counts are in
the list of steps outside it. When the job finishes the status box says so and links to
the first decision and to the results ("Start the review or show the results", "Show
the results", or "Show why it stopped"); the page is not reloaded under the reader, which
would send a screen reader back to the top. The fragment of a finished job carries `data-finished`, `data-state`, `data-title` and `data-summary`. `app.js` ("When a job
finishes") sets the tab title from `data-title` and, if the person chose "Notify me when it
finishes" (a button shown only where the `Notification` API exists and is not blocked; the
browser's permission question is asked only when it is used, by Enter or a click), shows one browser
notice with `data-summary` when the tab is in the background. Nothing is sent to the server.
A poll that fails (the server cannot be reached, or answers an error) is said once, in the
page's polite live region (the status box on the job page, the summary on a batch, a region
beside the documents list on My documents and a course): "This page could not check for news.
It will try again in a few seconds." (`_poll_failed.html`, `app.js` "A poll that fails"), in
the warning notice style; the next poll that succeeds hides it. A
page opened after the job finished says nothing more. There is no email: the app has no mail
provider in production. Without
JavaScript the status page does not reload by itself, because a reload the user did not
choose sends a screen reader back to the top each time (WCAG 2.2.1, failure F41; axe
rule `meta-refresh`, critical). It has a "refresh the status" link and, inside
`<noscript>`, an opt-in link to `/jobs/{id}?auto=1`, which adds a 15 s `<noscript>` meta
refresh until the job finishes and shows a "Stop reloading this page" link. Every page has a skip link, one
`<main>`, a labeled navigation, unique titles (prefixed "Error:" when a form has errors),
labels on every control, error summaries linked to fields, visible focus rings, and
status written in words, not color alone. After a failed form the error summary takes
focus (`autofocus` on a `tabindex="-1"` box, so it works without JavaScript), and so does
the first one-time notice after a redirect ("deleted"), because a live region present at
page load is not announced. While htmx polls, the status fragment carries a `<title>`
that htmx moves into the document title, so the tab title follows the status.

Following an error summary link would scroll the control to the top of the window and
cut off its label, hint and error message. `app.js` (as the GOV.UK error summary does)
scrolls the start of the field's `.field` wrapper to the top instead and focuses the
control without scrolling again; when the field is taller than the window (320 x 256,
which is 400% zoom, where a heading-level error alone wraps to 170 px) the focused
control stays in view with as much of the field as fits above it. Without JavaScript,
`scroll-margin-top: 8rem` on form controls keeps the label in view on wider screens.

`tests/test_web_keyboard_browser.py` is the keyboard-only walk (helpers in
`tests/fixtures/web/keyboard.py`): it presses Tab and Shift+Tab through every page of the app
at 1280, 390 and 320 CSS px and checks the skip link, that every stop is in the window, shows a
focus ring, is not covered and has a name, that Tab reaches every control with no trap and does
not change the page, and that the header, main and footer are visited in that order; then it
does the main flows with keys alone (sign in, upload, downloads, the review with Undo, an edit
and a refused one, the page tools, the Symbols screen, deleting a document and an account) and
checks where focus lands after each redirect. A redirect that names a fragment must name a
focusable element: the browser skips `autofocus` when the address has a fragment, which is why
the page tools redirect to `#page-tools-summary`. `tests/test_web_focus_style.py` checks the
ring's colors from the stylesheet. What they cover and do not is in `docs/acr/`.

`tests/test_web_browser.py` runs axe-core on every page (zero serious or critical
violations), including an unfinished job page with JavaScript on and as a no-JS browser
parses it; runs the WCAG 2.2 AA and best-practice rules at moderate and above; checks
every page at 320 CSS px with a long underscored file name (no test applies the WCAG
1.4.12 text-spacing override); checks where focus goes after errors and after deleting,
and that following an error summary link leaves the field's label and error message in
view, with and without JavaScript (`test_web_review_browser.py` does the same for the
heading-level and LaTeX errors at 320 CSS px); and walks the upload-to-review flow with
JavaScript off. `test_web_review_split_browser.py` runs the WCAG 2.2 AA and
best-practice rules (target size included) at moderate and above on every state of the
review screen at 1440 and 390 CSS px, checks 320 CSS px reflow with and without text
spacing, measures every mark (at least 24 x 24 CSS px), completes a whole review with
JavaScript off, checks that focus lands on the next decision's heading after each
decision, that shortcuts are on by default, can be turned off and never fire while typing, that the window stays at the top on load, and that the marks keep
their colors in forced-colors mode. `test_web_review_ux_browser.py` does the same at
1280 and 320 CSS px for the states the UX review fixes added (the readings marked, the
live check, "Use my edit anyway", the notice with Undo, your decisions, a stale write
refused, the page after the session ended, a draft put back) and checks the keyboard
flow: the first control of the decision within five Tab stops, Undo one Shift+Tab from
the heading that takes focus after a decision.

Contrast of the review screen's own colors (`tests/test_web_review_split.py` computes
them from `app.css`): mark outlines on the white page image at least 3:1 (decision
#7a4b00 7.4:1, selected #1a4fa0 7.9:1, optional #4b5a75 7.0:1, accepted #1d6b35 6.5:1),
white text on the numbered discs at least 4.5:1.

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
- SQLite has no row locks. A read that asks for one (`with_for_update`) begins its
  transaction with `BEGIN IMMEDIATE`, which takes the database's write lock, so two writers
  that read a row before changing it run one after the other, as on Postgres; two review
  tabs both save. Plain reads begin no transaction and never wait on a writer.
- A local SQLite database made by start-up cannot then be upgraded with Alembic (its
  tables already exist). Delete `.local/readablestem.db` if you need to test migrations.
- `7c1d9a4e2b60` adds `jobs.retention_mode` (server default `day`; old opt-in rows become
  `dev`), `jobs.title_override` and `jobs.contact_line`; the downgrade drops them.
- `3b8e5f1a9d27` (after `7c1d9a4e2b60`) adds `jobs.exam_mode` (server default false); the
  downgrade drops it.
- The jobs work (docs/web.md sections above) adds, in this order: `e2b6d1f84a30` (`jobs.revises_job_id`,
  `jobs.carried_json`), `f7a3c9d20b15` (`step_records`, `jobs.retries`, `jobs.attempts_at_retry`),
  `a8c4e0b61d97` (`pending_uploads`, `jobs.part_group`, `jobs.part_label`) and `b1d5f7a29c46`
  (`jobs.is_sample`; its downgrade deletes the sample documents first). `tests/test_web_jobs_migrations.py`
  runs each one up and down on SQLite and `tests/test_web_postgres.py` on Postgres.
- After them, in this order and as the one chain (one head): `5e2b8d70a3c1` (`linked_emails`,
  `login_links`: the sign-in fallback; made on the same parent as the jobs work and put after
  it when the two were merged) and `d3f8a1c5b920` (`upload_results`: the answer to an upload of
  several files, kept an hour). `tests/test_web_migrations.py` checks the chain, the one head
  and both downgrades.
- `8b1d5f3a9e04` (step facts, after `c2f4a8d61e57`): the tables `job_calls`, `job_stages`
  and `job_not_finished` (operations.md, "Step facts and the step report"). Additive; the
  downgrade drops them.
  `tests/test_web_jobs_migrations.py` runs it up and down on SQLite.
- `a6c2e9f4b713` (open sign-up): `users.access_tier` (server default
  `invited`, which is also the backfill: every existing account was added by an admin),
  `spend_days.open_spent_usd` and `open_held_usd`, `quota_days.rereads` (all server default 0)
  and the tables `signup_days`, `spend_holds` and `deleted_accounts`. Additive, so a release from before it keeps working on the
  migrated schema; the downgrade drops them. `tests/test_web_open_signup_migration.py` runs it
  up and down on SQLite with real rows, and `tests/test_web_postgres.py` on Postgres.
- `e1a7c3b95d24` (ops monitoring): the tables `ops_heartbeat` (`backup` and `cron`, a time
  and a count note) and `erasure_ledger`, `quota_days.spent_usd` (server default 0),
  `spend_holds.user_id` and `signup_days.cap_warned` (server default false). Additive; the downgrade
  drops them. `a6c2e9f4b713` above is no longer the head.
- `b7f3d9a2e418` (spend holds, after `a6e2c8d4f013`): `spend_holds.attempt`, nullable. Additive; the
  downgrade drops it.
- `c4e7a2b9d150` (image pages, after `a6c2e9f4b713`): `jobs.image_pages` and `pending_uploads.image_pages`
  (ADR 0007). Additive; the downgrade drops them.
- `ecb0b22515e0`: `login_links.email`, the address an emailed sign-in link was sent to
  (nullable; links made before it prove nothing). Additive; the downgrade drops the column.
- `5d8e1f2a7c39` (the head as of 2026-11-04): `users.keep_week_default`, the Account page's "Keep new
  documents for 7 days by default" (server default false). Additive; the downgrade drops the column.
- `d3a8f1c5e692` (course grants, after `c5d9e1a3b7f4`): the table `course_grants` (`course_id` FK cascade, the sign-in address in lower case, `role` `view` or `review`; unique per course and address). Additive; the downgrade drops the table.
- `a6e2c8d4f013` (given back, after `d3a8f1c5e692`): `jobs.given_back` (integer, server default 0): how many times a stopped worker gave the running attempt back since the last "Try again". Additive; the downgrade drops the column.
- `f3c9a1d7e624` (queued time, after `d2b6e8a41c57`): `jobs.queued_at`, the last move into the queue (jobs waiting at the migration take their last start, else their upload), and `jobs.before_run`, `jobs.unfinished_code` and `jobs.unfinished_at` ("A new run that does not finish"). Additive; the downgrade drops the columns.
- `b7112167eb0d` (job shares): the table `job_shares` (`job_id`, the sign-in address in
  lower case, `role` `view` or `review`; unique per document and address). Additive: nothing else
  changes, and the downgrade drops the table (the shares are lost, the documents are not).
  `a6c2e9f4b713` and `e1a7c3b95d24` above are no longer the head.
- `8b3d5f0e2a71` (the one submit rule, after `7b1d3e9a4c28`, which is after the released
  `8b1d5f3a9e04`): the table `request_tokens`
  (`user_id`, nullable for account deletion's own row; `token`; `route`, the form key;
  `outcome`, the status, redirect target and notices; `created_at`), unique on
  `(user_id, token)`. Content-free: a random token, the form and the answer. Additive; the
  downgrade drops the table. `tests/test_web_jobs_migrations.py` runs it up and down on
  SQLite and `tests/test_web_postgres.py` on Postgres.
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
| `uv run pytest -m browser tests/test_web_browser.py` | Chromium: axe-core on every page, CSP, htmx polling, no-JS flow |
| `uv run pytest -m browser tests/test_web_auth_browser.py` | Chromium: the sign-in pages with Microsoft set up (axe, 320 px reflow) and the whole Microsoft round trip under the real CSP |
| `uv run pytest -m browser tests/test_web_open_signup_browser.py` | Chromium, open sign-up: the account, delete-confirmation, blocked, sign-ups-full, sign-in, privacy, terms and limits pages and the admin page with blocked accounts pass axe (WCAG 2.2 AA and best practice), reflow at 320 px, and deleting an account works without JavaScript |
| `uv run pytest tests/test_web_review_bulk_accept.py` | Review at scale: bulk accepts (states, CSRF, ownership, stale, Undo), the filter, report links, leave-a-page-out |
| `uv run pytest -m browser tests/test_web_scale_browser.py` | Chromium: the new controls by keyboard, axe at 1280 and 320 px, forced colors and reduced motion, target sizes, the finish notice with a stubbed Notification |
| `uv run pytest -m browser tests/test_web_review_split_browser.py` | Chromium: the review screen (axe at 1440 and 390 px, reflow, target size, no-JS completion, focus, shortcuts, forced colors) |
| `uv run pytest -m browser tests/test_web_review_figures_browser.py` | Chromium: the figure card with a long description and a data table (axe at 1440 and 390 px, as shown, after a refused edit and with the table added; no sideways scrolling at 320 px, and every number in a six-column table on one line; "Add the data table" then "Remove the data table" without JavaScript) |
| `uv run pytest tests/test_carry_edits.py tests/test_web_carry_edits.py` | Edits carried to a revised file or a document tried again: words, headings, pictures and equations added, pages left out, descriptions; carried only onto an unchanged item (rules on small results, then the whole path with real PDFs and renders) |
| `uv run pytest tests/test_web_edits_record_exports.py` | Every new edit on the review record (who, when, what), every edit route marking the file out of date, and download, view, Canvas, cartridge, download all and the record making it again |
| `uv run pytest tests/test_web_office_upload_together.py` | Word files among several files, a large Word file kept for choosing its pages, Word as a revised version, the time budget of one upload |
| `uv run pytest tests/test_web_record.py` | The review record: the page and the CSV, decisions with who and when, what was not checked, no "certification", owner only, nothing changed by asking, formula-safe cells |
| `uv run pytest tests/test_notation_suggest.py tests/test_web_course_suggestions.py` | Notation suggested from documents: what is found and guessed, the course and job pages, checking and meanings, ownership, CSRF, skipped duplicates, logs without symbols |
| `uv run pytest tests/test_web_courses.py` | Courses and notation: the flag off, ownership (404), CSRF, every accepted symbol form and the errors, the upload's course, the worker's options, the review card and "remember", logs without course content, erasure |
| `uv run pytest -m browser tests/test_web_courses_browser.py` | Chromium: axe on every courses page and error state, the upload choice, the job page and the remember offer; 320 px reflow with text spacing; the whole flow without JavaScript |
| `uv run pytest -m browser tests/test_web_job_page_browser.py` | Chromium: the job page in each state (axe at 1280 and 320 px, reflow with text spacing, htmx steps outside the live region, draft and language without JavaScript, the one-click download) |
| `uv run pytest -m browser tests/test_web_ux_browser.py` | Chromium: My documents, the posting help, the questions after a download, the deleted-document page and the usage tables (axe at 1280 and 320 px, reflow with text spacing, no-JS), local times, the upload check, the list refreshing with focus kept |
| `uv run pytest tests/test_page_types_pipeline.py` | Hidden text and kept pages through layout, the pipeline and the app (synthetic fixtures, offline model client): handwritten and scanned PDFs refused before any quota, the job page's outcome, one card per group on both review screens, one click keeping every page, a refused action |
| `uv run pytest -m browser tests/test_page_types_browser.py` | Chromium: a course PDF with typed, handwritten and scanned pages (axe at 1440 and 390 px before and after the pages are kept, 320 px reflow with text spacing, the group decision without JavaScript) |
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
