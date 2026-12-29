# Deployment settings: models, spend limits, sizing and sign-in

How the numbers and settings behind a deployment were chosen, and what they mean on any host. The
deploy itself, on Railway, is [deploy-railway.md](deploy-railway.md); day-to-day running is
[operations.md](operations.md). Production runs on Claude (`MODEL_PROVIDER=anthropic`); OpenAI stays
supported.

## Using Claude (Anthropic) instead of OpenAI

`MODEL_PROVIDER=anthropic` answers every model request with the Claude API instead
(`models/anthropic_client.py`); OpenAI is then not called at all. Anthropic becomes a data
processor for the app, so the privacy page changes with the setting and
`readablestem ops launch-check` flags a deployment whose rendered page does not name Anthropic.

1. In the Anthropic Console, create a workspace for the app (for example "ReadableSTEM prod")
   and an API key inside it. **Use a workspace-scoped key.** A key that is not scoped to a
   workspace (an organization-level key) is refused with HTTP 400 "This API key is not
   scoped to a workspace" unless every request carries the workspace id. The id is
   `ANTHROPIC_WORKSPACE_ID` (`wrkspc_...`; the client sends it as the `anthropic-workspace-id`
   header). Set it only for such a key; the settings cannot tell the two kinds of key apart
   (the key text does not say), so a deployment with an organization-level key and no id
   starts, and then fails each model call with that 400 (`call:<model>:outcome:api_error`
   in the aggregates, HTTP status 400 in the log lines).
2. Cap spend in the Console: **Settings > Limits** for the workspace (a monthly spend limit)
   and usage alerts. The app has its own daily and per-job caps, but the provider's limit is the
   only one that survives a bug in this code, so set it before the first deploy. (On OpenAI:
   **Project settings > Limits > Spend**, with **Enforce a hard limit** on; without that switch
   the limit only sends alerts. Checked 2026-10-07.)
3. Set `MODEL_PROVIDER=anthropic` and `ANTHROPIC_API_KEY` on the service; `OPENAI_API_KEY` is not
   needed. Optional: `ANTHROPIC_WORKSPACE_ID`,
   `ANTHROPIC_MAIN_MODEL` and `ANTHROPIC_CHEAP_MODEL` (the defaults are in `config.py`, the
   production values in `ops/production.profile.toml`). Models without a price in
   `models/pricing.py` are refused at start-up.
4. Locally, the same names go in `.env` (`.env.example`). `Settings.check_production` asks
   for `ANTHROPIC_API_KEY` instead of `OPENAI_API_KEY` when the provider is anthropic.

Things that differ from OpenAI, all on by default and safe to leave:

- `claude-opus-5-6` and `claude-sonnet-5-6` cannot turn thinking off; the control is `ANTHROPIC_EFFORT_MAIN` (default `medium`) and
  `ANTHROPIC_EFFORT_CHEAP` (default `low`). Thinking is billed as output, and it counts
  toward `max_tokens`, so each request asks for the step's output limit plus a
  2,048-token thinking allowance (`THINKING_ALLOWANCE_TOKENS`). Measured on the held-out
  run (2,405 Claude calls): the largest answer was 707 output tokens, 671 of them
  thinking, and none was cut off. The equation step asks for 1,024 answer tokens on
  Claude (2,048 on OpenAI, whose reasoning is counted inside the limit).
- One step can have a model of its own, with its own effort: `ANTHROPIC_STEP_MODELS`, for
  example `{"figure": "claude-opus-5-6:high"}` (steps `equation`, `figure`, `table`,
  `page_order`, `page_reader`, `second_look`; without an effort, the step's own or `ANTHROPIC_EFFORT_MAIN`).
  The main model is its fallback. The page reader starts only on what it was measured on.
- Refusals: a request that a model's safety classifiers decline is a `refused` outcome, and goes
  once to the other model (`Settings.fallback_for`; a page reader's request to
  `claude-opus-5-6`, `models/router.py`). Anthropic's own `fallbacks` is not used: it answers
  with an earlier model.
- Prices: `models/pricing.py` holds the price of every model the app can call (input, output,
  cache read and write, and the date they were checked) and refuses a model with no row. They
  are not copied here.
- The instructions are cached (5 minutes), so from a job's second call on, the instruction
  tokens are billed at the cache-read rate. The cache can be read only once the first answer
  that writes it has begun, so when a step's instructions were not sent in the last 4 minutes,
  its first call goes alone and the calls sent with it wait for its answer to begin (at most
  30 s): the instructions are written once, not once per call in flight.
- A reservation (the amount held before each call, then replaced by the real cost) is
  larger than on OpenAI because it covers thinking and the image. The worst case, below,
  is what a step with no measured size holds; a step with one holds the smaller of the two
  (see "Measured sizes"). It prices the crop that is actually sent: Claude counts a PNG at about width x height / 750 tokens (scaled to at
  most 2,576 px on the long edge, capped near 4,800 tokens; measured with the free
  token-counting endpoint on 2026-10-14), with a 1.35 allowance for newer tokenizers. For
  a typical 600 x 200 equation crop and for a 2,048 px crop the worst case per call and model
  is what `models.pricing.reservation_usd` returns. It used to be a flat 6,500 image tokens
  plus an 8,192-token thinking allowance, which came to more than the whole one-page job
  budget, so a one-page upload could not make a single call and every element came back
  "not converted"
  (`budget_job_usd`). `tests/test_models_pricing_images.py` keeps the reservation an upper
  bound of what a call can bill.
- **Measured sizes (WS10.4).** For the steps that were measured, the reservation is the
  smaller of that worst case and a size fixed from the calls of the corpus replay (39
  uploads, 1,376 calls, measured 2026-11-18; `models/pricing.py`, `RESERVATIONS`): twice
  the dearest call of the step and model, rounded up (the sizes are in `RESERVATIONS`, not
  copied here). A call holds the smaller of its worst case and its size
  (`reservation_usd`). A step with no row (OpenAI) keeps the worst case: no
  call of those steps is in the recordings. The table has no setting: a size changes with a
  new measurement. In the replay no call settled above its reservation. A call that is
  charged at its reservation because no usage came back (a timeout after the send) is stored
  with `job_calls.billed_unseen_usd` and is totaled apart from settled spend on `/admin` and
  in `ops step-report`.
- **A cap never refuses what a settle would free.** A reservation that does not fit under a
  job or day cap while other calls of the job are in flight waits for one of them to settle
  and is tried again, for at most three rounds of 120 s in all (`SETTLE_WAIT_ROUNDS`), the job's
  other reservations queueing behind it in order, so the small holds that keep coming cannot take
  the room it waits for; the job stops only if it still does not fit. A caller that keeps holds while it asks for more (the
  eval CLI's batch client) asks with `wait=False`: one plain attempt, no line and no wait, so it never
  waits on its own holds. A
  `--max-usd`, or a `MAX_USD_PER_JOB` set in production, below one largest reservation for
  each step the job runs at once (`ops.limits.run_cap_problem`) is refused when it is set.
- **Spent and held.** `jobs.cost_usd` is spent plus what the calls in flight hold, because
  the caps count both. `jobs.held_usd` is the part of it that is held, and
  `Job.settled_usd` (`cost_usd - held_usd`) is what the job has spent. A page that shows a
  running cost shows `settled_usd`, which never exceeds the final figure, and may say
  "up to $X held" from `held_usd`.

## Spend limits

**With every typed page read by the page reader** (`PAGE_READER_TYPED_PAGES=true`), measured
2026-12-25 on 125 typed pages, one or two a file, at list price with the close-ups of figures: mean
$0.057 a page, median $0.035, 90th percentile $0.110, the dearest $0.77 (a wall poster read three
times). The limits stayed as they were, so they now bound the pages of a day:

| Limit | Pages at the mean |
|---|---|
| `DAILY_SPEND_CAP_USD` $10, the whole site | about 175 |
| `OPEN_TIER_DAILY_SPEND_CAP_USD` $4, all new accounts together | about 70 |
| `OPEN_TIER_USER_DAILY_SPEND_CAP_USD` $1, one new account | about 13 (a call needs $0.235 free, so reading stops at about $0.77) |
| `MAX_USD_PER_JOB` $6, one document | about 105; at $0.110 a page (the 90th percentile) about 52 |

**With the second look on** (`FEATURE_SECOND_LOOK=true`, [page-reader.md](page-reader.md), "The
second look") a page costs about $0.022 more, so about $0.079 at the mean, and the same limits
bound fewer pages: the whole site about 125 a day, all new accounts together about 50, one new
account about 10, one document about 75. The second look runs once every page is read, so what one
document's cap leaves short is the check, not the reading: a page it did not reach stands as
it was built, with an optional note.

A page past a limit keeps layout's text, and the job page says so. `readablestem ops launch-check`
therefore warns that the daily cap is below one invited user's quota of 300 pages: that is true and
accepted, because the caps bound the money.

`readablestem eval cost` measures a page from a replay of the test corpus, by page kind and
by step, and `readablestem eval speed` the seconds and the memory (eval.md, "What a page
costs, how long it takes"). The two figures the public pages are built from,
`TYPICAL_PAGE_USD` and `DENSE_PAGE_USD`, are kept in `ops/limits.py` (with the values) and are
changed only from a replay of held-out documents.

The planning rate is `PLANNING_USD_PER_PAGE` in `ops/limits.py`, the mean page's cost
(`SECOND_LOOK_USD_PER_PAGE` more with the second look on);
a document of the most pages one job takes (`MAX_PAGES_PER_JOB`) at that rate costs that
many times it. Worst-case reservations are `models.pricing.reservation_usd`; eight
calls are in flight at once (`MODEL_CONCURRENCY`, "Concurrency" below).

| Setting | Claude | OpenAI | Why |
|---|---|---|---|
| `MAX_USD_PER_PAGE` | **$1.00** | $0.30 | A job's cap is at most this times its pages, and holds count: a one-page job holds as many calls at once as its cap allows (seven at $0.14; four with long descriptions: "Concurrency"). $1.00 is also the most a runaway one-page job can spend |
| `MAX_USD_PER_JOB` | **$6.00** | $6.00 | With every typed page read, a 100-page document of average pages is about $5.70 (above); a dearer one stops part way and keeps layout's text for the rest. It was $3.00 and $2.00 when a job took 30 pages |
| `MAX_MODEL_CALLS_PER_JOB` / `_PER_PAGE` | 1200 / 80 | 1200 / 80 | Measured 2-2.7 calls a page before the model's page order. That step (on since 0.5.23) adds one call a page (none on a page the page reader builds), two when a call falls back to the other model (the held-out run: 1,013 calls for 1,013 pages), so 3-3.7 a page and about 370 calls for 100 pages: 3x room. Our own densest 100-page test document (equations, figures and tables on most pages) made 652 calls with the offline client before the step, so about 752 with it, which the old 400 would have stopped at about 53 pages. The step also runs layout a second time when an answer holds: the 100-page bench document (offline client, production profile, one core, 2026-11-27) took 54.7 s and 568 MB peak with it on against 30.8 s and 523 MB with it off, the second layout run 18.8 s of the difference |
| `IMAGE_PAGES_USD_PER_PAGE` / `IMAGE_PAGES_MAX_USD_PER_JOB` | **$0.25** / **$7.50** (only with `FEATURE_IMAGE_PAGES=true`) | any | A job that asked for its scanned and handwritten pages to be converted may spend this much per page of the document, at most this per job (the main model reads a page for $0.10 to $0.13; $0.33 for the densest held-out paper's pages). At $7.50 a job (unchanged when the page limit went from 30 to 100) a fully scanned document is converted to about 55 pages at the measured $0.136 a page and stops on the cap after that ("not converted" pages, as for any budget stop); a typed 100-page document is not affected. The daily cap and the open pool still bound it |
| `FEATURE_PAGE_READER` / `page_reader` in `ANTHROPIC_STEP_MODELS` | **on from 2026-12-12 UTC** / `claude-sonnet-5-6` | refused at start-up | New in 0.5.29; on in production from 2026-12-12 UTC for typed pages with maths (a start before that day is refused: the privacy row's start). On, each typed page with maths is read by one whole-page call; with `PAGE_READER_SCANS=true` (**on from 2026-12-13 UTC**; a start before that day is refused: the privacy row `page_reader_scans`'s start) each page the image-page pass would read is too; with `PAGE_READER_TYPED_PAGES=true` (**on from 0.5.39**; a production start with it on is refused before 2026-12-26, the start of its privacy row `page_reader_typed`) every other typed page is too ("Large documents with every page read", below). Each is one whole-page call on that model (output cap 16,000 tokens, thinking included) and each figure on it by one 400 dpi close-up; every call reserves its worst case on that model. Start-up is refused for a (model, prompt version) pair that was never measured. It went on after a blind-graded run over 11 real course PDFs: typed maths pages with a high-severity error 2 of 45 with the reader against 10 of 45 before. Scanned pages follow after OP-46 step 3 and a second run over the course PDFs: a high-severity error on 19 of 31 switched pages with the reader against 21 of 31 without (`docs/page-reader.md`) |
| `DAILY_SPEND_CAP_USD` | **$10** (set by you) | any | The bound on a busy day's money, about 175 pages at the mean; the page quotas below are above what it pays for |
| `PER_USER_DAILY_PAGE_QUOTA` | **300** (set by you) | any | Three full-size (100-page) documents a day each; a course week of lecture notes |
| `SIGNUP_MODE` | `allowlist` (default), **`open`** for a beta anyone can try | any | See "Open sign-up" below |
| `OPEN_TIER_DAILY_PAGE_QUOTA` / `OPEN_TIER_DAILY_REREADS` | **150** / **30** | any | The most pages and marked regions a new account can ask for a day; its $1 stops the reading long before, and the public pages say that number first |
| `MAX_NEW_ACCOUNTS_PER_DAY` | **100** | any | Stops a flood of sign-ups; the pool below, not this count, bounds the money |
| `OPEN_TIER_DAILY_SPEND_CAP_USD` | **$4** | any | Inside `DAILY_SPEND_CAP_USD`; about 70 pages a day at the mean for all new accounts together. The value is not in `ops/production.profile.toml` (it is listed there as an operations setting, never valued), and the live value was not read: $4 is the code default |
| `OPEN_TIER_USER_DAILY_SPEND_CAP_USD` | **$1** | any | One new account's share of that pool: about 13 pages at the mean |

**Large documents with every page read** (`PAGE_READER_TYPED_PAGES`; worked out 2026-12-23 from
the recorded 5.6 answers and the code, not from a live 100-page run). A 100-page typed document asks
one page reader request a page and one close-up for each figure the reader describes: 100 to about
250 requests, against `MAX_MODEL_CALLS_PER_JOB` 1200. The dearest call holds $0.235, so eight at once
hold $1.88.

| Document | Cost a page | 100 pages | Against `MAX_USD_PER_JOB` $6 |
|---|---:|---:|---|
| Mostly words, some math | about $0.03 | $3 | fits |
| Textbook chapters with math and figures (`r15`, `r16`, `r18`) | $0.075 to $0.081 | $7.5 to $8.1 | stops at about page 75 |
| The dearest corpus paper (`r17`) | $0.131 | $13 | stops at about page 45 |

The last two rows are nearly the same with the setting off, because most of their pages hold math and
are the reader's already. A job that stops keeps every page: the ones the reader did not get to are
their pictures with the PDF's own text lines, and "Convert the missing items" reads them later. Time is not the limit: at eight at once and about 26 seconds a page
(7 answers that kept their time) 100 pages take about 6 minutes, 10 with close-ups, against a job
limit of about an hour. One such document also uses most of the open tier's $4 a day.

If you set `MAX_USD_PER_PAGE`/`MAX_USD_PER_JOB` yourself, they apply to whichever provider
is selected. The worst case for the day: $10 a day is $300 a month; the Anthropic
workspace limit is the hard stop above that.

**Open sign-up.** With `SIGNUP_MODE=open` accounts that signed themselves up (the open tier)
get the lower daily limits above and draw on `OPEN_TIER_DAILY_SPEND_CAP_USD`, a pool that is a
share of `DAILY_SPEND_CAP_USD` and not extra money: the day can never pass the cap, and
strangers can take at most the pool from the instructors' budget. When the pool is spent,
uploads from new accounts are paused until midnight UTC and invited people are not affected.
`readablestem ops launch-check` warns about a pool larger than the daily cap, smaller than one
call, or a new-account page quota above the invited one. The provider's monthly workspace limit
stays the hard stop.

`Settings.check_production` refuses to start when a number cannot work for the provider: a page or
job cap below one call's reservation, or a daily cap below `MODEL_CONCURRENCY` calls held at once. `readablestem ops
launch-check` lists the softer problems too: a job cap a normal document comes near or a runaway would run far past (over
25x), a daily cap under one job's cap or one user's quota, a quota (an invited one or a new account's) under one full-size
document. The table step's reservation is $0.53 a call. The check (`ops/limits.py`) then
refuses a `MAX_USD_PER_PAGE` under $0.53 and warns about a `MAX_USD_PER_JOB` under a 100-page
document's cost plus one call's hold (near its cap a job's calls wait for the open holds to settle,
so one is enough). `MAX_USD_PER_PAGE=2.20` (a one-page job
then holds four calls at once; $0.53 would make its table and equation steps run one after
another; the Claude default $1.00 holds one) goes with `MAX_USD_PER_JOB` at the default $6.00; the daily cap of $10 stays and the quota is 300 pages.

To measure again: `uv run --env-file .env readablestem convert FILE.pdf --out out.html
--max-usd 1.5 --fresh` (answers kept from an earlier run would cost nothing). Without `--concurrency` the command runs as many steps at once as the cap
can hold; with one given, a small `--max-usd` stops a Claude run early, because the calls
in flight each hold a reservation against it (use at least $1, or `--concurrency 1`).

### Concurrency

`MODEL_CONCURRENCY` (default 8, 1 to 16) is how many equation, figure and table steps of
one conversion run at once. Model calls are I/O-bound, so a dense document's model phase
is roughly 1/concurrency of the summed call latencies: with 82 calls of about 1.5 s
(offline client, simulated latency) a 12-page document took 35.3 s at 4 (the old default) and 19.3 s at 8, the
model phase 32.0 s and 17.3 s. Three things keep 8 safe:

- *Spend.* Every step holds its worst-case reservation while its request is out, and a
  refused reservation stops all model work of the job. The worker therefore passes
  `ops.limits.affordable_concurrency`: `MODEL_CONCURRENCY`, or fewer when the money left
  for the job (its cap minus what earlier attempts spent) or for the day could not hold
  that many reservations. A one-page job on Claude ($1.00 cap, $0.14 a call) runs seven;
  one with long descriptions runs four. The caps themselves are unchanged. The convert
  command does the same for `--max-usd`.
- *Rate limits.* A 429 is sent again after the provider's `retry-after`, like a request to a
  failing service: two documents share the key's limit, so neither may lose its pages to it after
  `MODEL_MAX_RETRIES` tries. This goes on for up to 10 minutes while no request is answered, and a minute more when one is
  (`models.base.LONG_OUTAGE_S`; docs/web.md, "An outage costs time, not pages"), and for about a
  minute while others are answered all along, or when the 429 has no `retry-after`. For an account with no credit only `MODEL_MAX_RETRIES` tries are made. A 429 also
  pauses every other request of the process for that long (`models.base.RateGate`, one per
  provider), so the steps do not each send into the same limit. Raise your Anthropic tier, or set `MODEL_CONCURRENCY`
  lower, if the logs show `model_call_retry` with status 429 often.
- *CPU and memory.* The steps only wait on the network; layout, cropping and assembly are
  on one thread, so eight in flight add no CPU use to speak of.

## Content features

Tables, long descriptions and course notation are part of every conversion; no setting turns
them off. The other switches are variables of the service; which are on in production is in the
production profile, `src/readablestem/ops/production.profile.toml`. Choices for the beta, and why:

| Setting | Beta | Why |
|---|---|---|
| `FEEDBACK_URL` | empty | The footer then links to an email to `CONTACT_EMAIL`. A form service is a new data processor; name it on the privacy page first |

## Layout and the first job

Layout is one thread of PyMuPDF work before the first model call (`MODEL_CONCURRENCY` cannot
shorten it), and most of it is the table detector. Three changes shorten that part and keep
the result byte for byte the same (checked on 46 PDFs of the repository with every content
feature on, and on the replay of the committed proof bundle):

- the detector runs only on pages that could hold a table (docs/tables.md, "Which pages
  are looked at"): on the 12-page fixture document the time to the first model call fell
  from 4.4-5.1 s to 2.5-2.7 s; on two OpenStax sections the layout took 3.9 s and 4.3 s
  before and 2.8 s and 2.4 s after (a page with boxed callouts cannot be skipped);
- the text pass and the heading decisions, which no step reads, run while the models
  answer instead of before the first request;
- the worker loads the table models when it starts (`PRELOAD_TABLE_MODELS`, production
  only; since conversions run in a child process, which loads them itself, this applies only to a
  conversion run in the web process), while it waits for its first job: the first conversion after a start no longer
  pays for them (6 pages: 9.3 s to 8.2 s here, 1.7 s of CPU moved out of the job; measured
  on a busy 16-core machine, so on one vCPU the saving is the 4-5 s the model load takes
  there).

## Sizing

Measured with `taskset -c 0` (one CPU) on the development box, Python 3.12, SLANet table
model loaded, load average 5-9 from other jobs (wall times are upper bounds; CPU seconds
are not affected):

| Run | CPU seconds (user + system) | Wall | Peak memory |
|---|---|---|---|
| 30 dense pages, fake models, tables off (4 runs) | 14.7-16.4 | 14.7-30.6 s | 437-456 MB |
| The same, tables on (3 runs) | 15.0-16.0 | 15.0-31.8 s | 437-453 MB |
| 30 pages mostly tables (35 tables), fake models, tables off / on (2 runs each) | 20.6-21.9 / 19.5-20.8 | 21.9-32.0 / 19.6-36.7 s | 444-456 MB |
| 30 dense pages, real Claude, tables off | 17.7 | 41.7 s | 497 MB |
| The same with long descriptions on | 19.5 | 51.2 s | 481 MB |
| 5 table pages, real Claude, tables off / on | 7.3 / 7.4 | 18.3 / 25.1 s | 475 / 474 MB |
| Web app + worker thread, the same table-heavy job, tables off / on (fake models) | 23.3 / 21.7 | 21.6 / 20.4 s for the job | 504 / 500 MB |

What follows from it:

- **CPU**: about 20 CPU-seconds for a 30-page document. With a real model
  the conversion waits on the API about half the time (CPU 43% busy), so **1 vCPU** is
  enough for one; the second document converting beside it can use a second.
- **Memory**: one such conversion peaks near 0.5 GB including the web app. What a 100-page
  document needs, and what to allow: deploy-railway.md, "Memory, CPU and request size".
- **Speed**: 1.4-1.7 s a page on Claude, so a 30-page document is done in about a minute.
  Pages stay responsive meanwhile: a job page answered in 10 ms (median) and 155 ms (worst)
  while a 30-page conversion ran on the single CPU.
- **Database connections**: each instance pools up to 10 (5 plus 5 overflow).
- **Worker**: two jobs at a time per instance, at most one of them over 20 pages, and the second only
  while 5 GB of memory is free (docs/web.md, "Worker"; `CONVERSIONS_AT_ONCE=1` makes it one);
  the model steps inside each run 8 at once
  (`MODEL_CONCURRENCY`, "Concurrency" above; fewer when the job's caps could not hold that many
  reservations; the CPU is not the limit).
  `WORKER_POLL_S=2`. The job time limit is 180 s plus 30 s a page, and 230 s more with the second look on (18 minutes for 30
  pages: 20x the measurement); it was 300 s plus 90 s a page. A job claimed again after a
  crash counts an attempt; three attempts end in `lease_expired`. On SIGTERM the worker
  stops claiming at once and ends each running job's lease and gives its attempt back, so the
  next worker picks it up without waiting two minutes, and deploys do not use up the job's attempts. A job given back reads "Restarting" while it waits, and is
  given back at most 3 times for each try (`jobs.given_back`): after that a stop counts as a lost
  attempt, so a job that gets every worker stopped still ends in `lease_expired`.

## Word and PowerPoint uploads (T3-30)

The upload form takes `.docx` and `.pptx` files only where LibreOffice is installed.
The image does **not** include it by default: it adds a few hundred megabytes. To turn it on:

1. Build the image with LibreOffice: `docker build --build-arg INSTALL_LIBREOFFICE=true .`
   (on Railway, the service variable: deploy-railway.md, "LibreOffice").
   It installs the Writer and Impress components without the graphical interface, and three
   metric-compatible fonts (Carlito for Calibri, Caladea for Cambria, Liberation).
2. Allow the service 2 GB of memory (deploy-railway.md, "Memory, CPU and request size").
3. Read the privacy page's new line (it appears when the form takes these files).

With no LibreOffice in the image nothing else changes: the form takes PDFs only and a Word
file is refused with a message that says to save it as a PDF. `OFFICE_INPUT_ENABLED=false`
turns it off where it is installed.

## Google sign-in client

1. In the Google Cloud console, in a project for the app, open **Google Auth Platform**. Under
   **Branding** set the app name and support email; under **Audience** choose
   **External** and leave it in **Testing**, then add each beta instructor as a test
   user. With `SIGNUP_MODE=allowlist` only allowlisted accounts can use the app anyway
   (`readablestem users allow`); with `open` anyone who signs in can, so publish the consent
   screen when you open sign-up.
2. **Clients > Create client**, application type **Web application**.
3. **Authorized redirect URIs**: add `https://YOUR_HOST/auth/callback` (production:
   `https://readablestem.com/auth/callback`). Google requires https (only localhost may use
   http), an exact match, and no wildcards. For local development add `http://localhost:8000/auth/callback`.
4. Copy the **client ID** (goes in `GOOGLE_CLIENT_ID`) and the **client secret** (goes in
   `GOOGLE_CLIENT_SECRET`).

The app always sends `redirect_uri = BASE_URL + /auth/callback`, and keeps the sign-in
state in a cookie on the host it was started from. So sign-in only works on the host
`BASE_URL` names: registering a second URI does not let you sign in at another host.

## Microsoft sign-in app (Entra ID)

Optional. With this, instructors sign in with their university account ("Sign in with your
university account (Microsoft)", shown first; Google stays as the second button). Skip
it to offer Google only. One app registration serves every university; which
universities may use it is the app's setting `MS_ALLOWED_TENANTS`, not the registration.
How the app checks the tokens: web.md, "Sign-in, sessions and CSRF". Labels below are
from the Microsoft Entra admin center as documented on learn.microsoft.com (checked
2026-10-09).

1. Sign in to the Microsoft Entra admin center (entra.microsoft.com) with an account
   that may register apps (at least **Application Developer**) in the directory that
   will own the app: your own (a free Microsoft Entra tenant works), not a university's.
2. **Entra ID > App registrations > New registration.** Name: `ReadableSTEM` (people see it
   on Microsoft's sign-in and consent pages). **Supported account types: Multiple Entra
   ID tenants** (older wording: "Accounts in any organizational directory", multitenant).
   Not the option that adds personal Microsoft accounts. **Register.**
3. On **Overview**, copy the **Application (client) ID**: it goes in `MS_CLIENT_ID`.
4. **Authentication > Redirect URI configuration > Add Redirect URI > Web**, and add
   `https://YOUR_HOST/auth/microsoft/callback`, and for local development
   `http://localhost:8000/auth/microsoft/callback` (Microsoft allows http only for localhost). The app sends `BASE_URL + /auth/microsoft/callback`;
   as for Google, sign-in only works on the `BASE_URL` host.
5. **ID tokens: nothing to check.** Leave both boxes under **Implicit grant and hybrid
   flows** unchecked. The app uses the authorisation code flow with PKCE, and the ID token
   comes back from the token request, not through the browser.
6. **Certificates & secrets > Client secrets > New client secret.** Pick an expiry (at
   most 24 months; Microsoft recommends under 12) and write the date in your calendar:
   on that day Microsoft sign-in stops until you rotate it (deploy-railway.md, "Microsoft
   sign-in on Railway", step 2). Copy the **Value** (not the Secret ID) into
   `MS_CLIENT_SECRET`; it is shown once. Microsoft recommends
   a certificate over a secret for production; the app takes a secret, as for Google.
7. **API permissions.** The app asks only for `openid profile email` (sign in, name,
   email address) and calls no Microsoft API. Under **Microsoft Graph (delegated)** keep
   `openid`, `profile` and `email`, and remove the `User.Read` permission added by
   default, so the approval page asks for as little as possible.
8. **Token configuration > Add optional claim > ID**, check `email` and `xms_edov`, and
   accept the offer to turn on the Graph `email` permission. `xms_edov` says whether the
   directory has verified the owner of the email's domain; the app ignores an email
   claim it marks false and uses the sign-in name instead.
9. Find each university's **directory (tenant) id**: ask its IT team, or read it from
   `https://login.microsoftonline.com/UNIVERSITY_DOMAIN/v2.0/.well-known/openid-configuration`
   (the id in `issuer`). Someone from a university that is not listed sees "Your
   organization is not set up for this beta" with their directory id to send you. List
   the ids, comma-separated, in `MS_ALLOWED_TENANTS`. People still have to be
   on the allowlist (`readablestem users allow EMAIL`), with the address their university
   account has.
10. **Admin consent from the university's IT.** Many universities do not let staff
    approve a multi-tenant app themselves; then the first person to sign in sees "Need
    admin approval" on Microsoft's page. An IT administrator of that university approves the app once for
    everyone there, either in their own admin center (**Enterprise apps**, after
    someone has tried to sign in) or by opening this link (one line, with their
    directory id, your client id and your redirect URI):

    ```
    https://login.microsoftonline.com/UNIVERSITY_TENANT_ID/v2.0/adminconsent
      ?client_id=MS_CLIENT_ID&scope=openid%20profile%20email
      &redirect_uri=https%3A%2F%2FYOUR_HOST%2Fauth%2Fmicrosoft%2Fcallback
    ```

    It ends on the app's sign-in page with a short thank-you note.

TODO(Harish): ask each university's IT team for admin consent, and write the request
they will read: what the app is, that it signs people in only (no access to mail,
files or anything else in Microsoft 365: scopes `openid profile email`), who runs it,
and links to the privacy notice and terms. Some IT teams also ask for publisher
verification (a Microsoft AI Cloud Partner Program id on the registration's **Branding &
properties**) before they approve a multi-tenant app; only you can enrol for that.

## Uptime checks from GitHub

Set the repository variable `LIVE_URL` (Settings > Secrets and variables > Actions > Variables)
to the site's address, `https://readablestem.com` for production. The `uptime.yml` workflow then fetches `/readyz`, `/healthz/ops` and `/demo`
a few times a day (GitHub starts far fewer runs than the schedule asks for: operations.md), and fails (GitHub emails you) if one does not answer 2xx (`/healthz/ops` is
503 until the hourly cron and the daily backup have both reported). In a public repository GitHub disables scheduled
workflows after 60 days without activity; re-enable it from the Actions tab.

## Roll back

Code: deploy-railway.md, "Roll back".

Database: migrations only go forward. An older release starts against a schema that a
newer release migrated (it does not know that revision, logs `schema_ahead` and carries
on), so a rollback works as long as migrations are additive; it refuses only a
schema that is behind its own code. A release whose migration removes or renames
something cannot be rolled back by switching the code alone: the old code would fail on the missing
column. So write migrations in two releases (add the new thing, ship code that uses it,
remove the old thing later), and treat rolling back past a destructive migration as a
backup restore (or a forward fix).

Stored results are the other limit. A release reads the results that earlier releases stored,
not always the ones a later release stores. A newer release can store a value the older code
does not know: an element or fix kind, a notice code, a link kind, a run kind, a block role or a
source origin. The older release then does one of two things with it. It ignores it (a role it
has no word for loads as a plain paragraph), or it refuses to load the result: that document
is "Converted by a newer version", its page and its download work, and its review and settings
answer 409 with that sentence until the newer release is back (releases before 0.5.41 answer 500
on all but the download). Which of the two each release does is written in this section; write it here when
`PIPELINE_VERSION` is raised.

So the rule for a rollback is: roll back across a release that adds such a value only before the
first document has been converted, or converted again, or its file made again, by the newer release
(when `RENDER_VERSION` was raised an idle worker makes every document's file again, from ten minutes
after the start). After that, fix forward. A rollback across releases that add only values the older code ignores or reads
safely is safe at any time; what a reviewer loses is the words of the newest check lines until
the newer release is back. Before you roll back, read the changelog entries of the releases
in between.

Each release is checked by running, not by reading: the release's code stores a result that holds
every new value (every notice code its table knows, the new figure reason, each new stored field,
a review change of the new kind), and the previous release's code, in a worktree of its own, is
asked for the job page, the review screen and list, the record and its CSV, the student page and
its download, with the stored page kept and with it cleared; then one review change is made, so
that it writes the result back, and the keys it keeps and drops are compared. The result of 0.5.16
(run on 2026-11-21 against 0.5.15, `07a10cbc`): a PDF result with a page that could not be drawn
(`page_not_rendered`), all 58 notice codes and a split paragraph (`split_block`) loads, and every
page above answers 200, with decisions pending and with all of them made. A review change made by
0.5.15 keeps every key (it drops nothing), and 0.5.15 undoes the split. Two things are wrong
there, and only for a document that holds the new reason or the split. 0.5.15 has no words for
`page_not_rendered`: it serves the stored page as it is, but once it makes the page again (after a
review change, as a draft, or with the page cleared) the page that could not be drawn reads "No
description. This figure has no text description yet." and not "Not converted. This page could not
be shown.", so a student's file no longer says that the page is missing. And the record 0.5.15
writes leaves out the split. So roll back to 0.5.15 only before a document with a page that could
not be drawn has been converted by 0.5.16; after that, fix forward. The limit of 0.5.12 stands
for everything else: a release before 0.5.12 refuses a result that holds a link of kind "typed", a
notice code it does not know or the origin "docx", so do not roll back past 0.5.12 once a document
has been converted. 0.5.17 to 0.5.28 add optional fields only, which the release before ignores
(0.5.16 drops the links of a caption when it writes a result again). From 0.5.29, roll back to
0.5.28 only before the first page the page reader reads: its results hold two inline run kinds
("unsure", "handwritten") that 0.5.28 refuses. From 0.5.30, roll back to 0.5.29 only before the
first "Ask the model to read it again" on a scanned page's display and the first page the page reader reads: either
can store an other reading by "page_reader", which 0.5.29 refuses. From 0.5.31, roll back to 0.5.30 only before the
first reader page with a layer note (the text-layer check's note, a new note kind that 0.5.30
refuses; it is made when the check puts words back on a page the page reader built); after that,
fix forward. A roll-back to 0.5.30 shows a transcription's program code as plain paragraphs, its
fences as written and its indentation lost, in any page or export it makes again: readable, not
laid out as code. 0.5.32 and 0.5.33 store nothing new: roll back to 0.5.31 freely. 0.5.34 stores two check codes that 0.5.33 does not classify (`picture_writing_lost`, `values_printed_unchecked`). 0.5.33 fails closed on an unclassified code (`triage.asks` asks and logs an error) and keeps a stored `review="required"`, so a stored lost-writing decision stays asked and no decision is lost; a stored `values_printed_unchecked` note (optional on 0.5.34) may read as asking wherever 0.5.33 runs `asks` on stored checks, with an error logged each time. Rolling back to 0.5.33 is allowed: the cost is extra required cards for the chart figures that hold the note, and log noise; fix forward if that matters. The tables and data tables 0.5.34 wrote stay in stored results after a rollback. The later changes of 0.5.34 (one cell rule, the one outcome of a picture's copy, the `[unclear]` mark, the one shape of a lost table: no data table and the model's rows in the proposal, the layer rule's two cases, the deciding save) store no new check code and no new column: they use the codes above. From 0.5.35, roll back to 0.5.34 only before the first document with a printed table of contents is converted: an entry that ends in its page number stores that number as a run of a new kind (`page`), and 0.5.34 refuses to load a result that holds one; after that, fix forward. Nothing else 0.5.35 stores with the production settings is new (a stored result with `page_checks`, a `page_math` summary or `witness_*` fields still loads at 0.5.35; the fields are ignored). With the switch for route `r3` on (`PAGE_READER_TYPED_PAGES` since 0.5.38, `PAGE_READER_NO_MATH_PAGES` before; off in production), a result carries `page_routes` rows that 0.5.34 refuses to load: do not roll back to 0.5.34 after the first such result; fix forward. 0.5.36 stores no kind, notice code or origin that 0.5.35 refuses: roll back to 0.5.35 freely. Its new check code (`text.not_on_page` on a table or a figure) is unclassified in 0.5.35, which asks about it and logs an error, and its five new columns (`auth_identities.email`; `queued_at`, `before_run`, `unfinished_code` and `unfinished_at` on `jobs`) are ignored. 0.5.37 stores one new check code on a figure (`values_not_in_text`): 0.5.36 does not classify it, so it asks, as it should, and logs an error; and it reads a stored `long_description_unsure` as a note while the figure's stored `review` stays required. Its new page note (`signs_misnamed`) is shown by 0.5.36 as a neutral sentence with the code. Of several places that share one decision (a group key that opens with `sg-`), 0.5.36 draws only the first open one and counts the group as one: no decision is lost and none is made early. When 0.5.36 makes a page again it drops a link in a Word or LaTeX figure caption that also holds a formula. Roll back to 0.5.36 freely. 0.5.38 deletes the emailed sign-in link and drops the table `job_links`, which neither 0.5.37 nor 0.5.36 opens: what this changes allows a roll-back to either. 0.5.35 opens that table when a document is deleted and does not start without the shared secret of its old cron route (its start-up error names the variable), so before going back that far run `alembic downgrade f3c9a1d7e624` and set that variable. The reason `typed_text` and the notice codes `page_reader_unread` and `page_reader_stopped` are stored only with `PAGE_READER_TYPED_PAGES` on, and 0.5.37 refuses to load a result that holds one: with it on, turn the switch off rather than roll back past the release that has it. 0.5.37 does not know where a paragraph that runs over a page break is cut (`later_parts`): there, leaving out the page it starts on takes the whole paragraph, so after a roll-back convert such a document again before leaving out a page. 0.5.36 no longer writes a figure's two old field names (`data_values_from_text`, `data_table_added`) beside `data_basis`: a release from before 2026-12-09 (commit `d144daac`) reads a figure stored since as one whose table values were estimated and not added by a reviewer, so do not roll back past that commit.

From 0.5.39, roll back to 0.5.38 only before the first document with a photograph the page reader
described: its close-up outcome "photo" is one 0.5.38 refuses. After that, turn
`PAGE_READER_TYPED_PAGES` off instead, or fix forward. 0.5.38 does not know the check code
`none_printed` (it asks about that table as if it were a decision) and ignores the new optional fields
(`item_level`, `list_start`, `more_tables`), which it loses when it writes a result again. It never
opens `login_links`, so the migration can stay; before going back further, `alembic downgrade
a4d8e2f6b915` makes that table again, empty.

From 0.5.40, roll back to 0.5.39 freely while `FEATURE_SECOND_LOOK` is off: nothing new is stored.
Once it has been on, a result it checked holds fields and a decision source 0.5.39 refuses to
load: turn the switch off instead, or fix forward.

From 0.5.41, roll back to 0.5.40 only before the first document with a figure whose close-up was
`not_needed`: 0.5.40 refuses to load that outcome, so after that, fix forward. The rest it loads, but
it has no words for the notice `lines_missing` and the reasons `reader_service_failed`,
`reader_limit_reached` and `reader_answer_unusable`, and shows a note that stands apart inside its
paragraph. The migration (`jobs.opened_at`) only adds a column
and can stay; `alembic downgrade c6f1b3d8e047` drops it.

From 0.5.42, roll back to 0.5.41 freely. It ignores the day a person recorded that they read the
converted version against the original (`read_through_on`) and loses it when it writes a result
again. There is no migration.

From 0.5.43, roll back to 0.5.42 only if you must: a document converted since loads, but 0.5.42 ignores the
marks and footnote links in a table's cell with maths and loses them when it writes the result again, so such a
document has to be converted again afterwards. It reads a stored formula aloud as 0.5.43 wrote it. The migration (`jobs.pictures`) only adds a
column and can stay; `alembic downgrade d9e4a7c2b158` drops it.

From 0.5.44, roll back to 0.5.43 freely. A document converted since shows the formulas in its notes as LaTeX
until the newer release is back or it is converted again. There is no migration.

If data has to come back, restore a backup: operations.md, "Restoring for real".
