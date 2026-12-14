# Deploying ReadableSTEM to Google Cloud Run

> **The current deploy is on Railway: see [deploy-railway.md](deploy-railway.md).** This guide is the
> Google Cloud Run alternative (`deploy/deploy.sh`). It is still accurate for that path, and its
> sections on spend limits, content features, sizing and the sign-in clients apply to either host.

This walks through the first deploy, the parts that cannot be scripted (the model provider's
spend limit, Google sign-in client, the optional Microsoft sign-in app, custom domain), and
how to roll back. Day-to-day running is in [operations.md](operations.md). The beta runs on
Claude (`MODEL_PROVIDER=anthropic`); OpenAI stays supported and is the script's default.

**Harish's checklist is the next section: every step only he can do is marked HARISH.**

What you end up with:

```
Cloud Scheduler (hourly) ──POST /internal/cron/aggregate-and-purge──┐
Uptime check (/readyz, every 5 min) ──────────────────────────────┤
                                                                    ▼
Instructors ── https://your-domain ──> Cloud Run service "readablestem" (1-2 instances,
                                        web app + worker thread, CPU always on)
                                          │  secrets from Secret Manager
                                          ▼
                                        Cloud SQL Postgres 16 (db-f1-micro)
```

`deploy/deploy.sh` does everything in that picture. It is idempotent: re-running it skips
what already exists, so it is also how you ship a new version.

Every `gcloud` command in this guide and in the script was checked against the gcloud
reference (docs.cloud.google.com/sdk/gcloud/reference) and the Cloud Run, Cloud SQL and
Cloud Monitoring guides on 2026-10-07. Two features exist only as `gcloud beta`:
notification channels and Cloud Run domain mappings.

## First deploy: Harish's checklist

Everything marked **HARISH** needs your accounts, your money or your decision; the script
does the rest (it is safe to re-run). Do these in order. `PROJECT_ID`, `REGION` and the
other names are the ones in `deploy/.env.deploy`.

**1. HARISH: tools and sign-in.** Install the gcloud CLI (cloud.google.com/sdk), `uv`, and
`openssl`, then:

```sh
gcloud auth login
cd /path/to/your/checkout && uv sync          # the deploy checks your spend limits with it
```

**2. HARISH: Google Cloud project and billing** (step 1 has the reasoning):

```sh
gcloud billing accounts list                         # note the ID: XXXXXX-XXXXXX-XXXXXX
gcloud projects create readablestem-prod --name="ReadableSTEM"
gcloud billing projects link readablestem-prod --billing-account=XXXXXX-XXXXXX-XXXXXX
gcloud projects describe readablestem-prod --format='value(projectNumber)'   # note the number
```

**3. HARISH: Anthropic workspace, key and hard limit** (step 2, "Using Claude"). In the
Console: create a workspace "ReadableSTEM prod", create an API key inside it, then
**Settings > Limits** for that workspace: a monthly spend limit of **$100** (the app's own
daily cap of $10 makes $300 the most a month could ever cost; a real month of 3-5
instructors is under $15, see "Spend limits") and a usage alert at $25. Keep the key; you
type it into the script's hidden prompt. If the key is an organization-level key instead,
note the workspace id (`wrkspc_...`).

**4. HARISH: Google sign-in** (step 3). In the project's **Google Auth Platform**: Branding
(app name, support email), Audience **External**, **Testing**, test users = the beta
instructors; **Clients > Create client > Web application** with the authorized redirect
URI `https://readablestem-PROJECT_NUMBER.REGION.run.app/auth/callback` (the number from
item 2; Cloud Run's URL is predictable). Copy the client ID and the client secret.

**5. HARISH: settings file.**

```sh
cp deploy/deploy.env.example deploy/.env.deploy
$EDITOR deploy/.env.deploy
```

Fill `PROJECT_ID`, `REGION` (`us-central1` supports domain mappings), `BASE_URL` (the
run.app URL from item 4), `GOOGLE_CLIENT_ID`, `CONTACT_EMAIL`, `ADMIN_EMAILS` (you),
`ALERT_EMAIL`, `BILLING_ACCOUNT_ID` (item 2). Leave `MODEL_PROVIDER=anthropic`,
`DAILY_SPEND_CAP_USD=10`, `PER_USER_DAILY_PAGE_QUOTA=300`, the feature switches and the sizing
as shipped ("Spend limits", "Content features", "Sizing"). Leave every secret empty.

**6. HARISH: run the deploy** (15-20 minutes, mostly the Cloud SQL instance). It checks the
spend limits first, then creates the database (Postgres 16, `db-f1-micro`, one daily
backup), Secret Manager secrets, the migration job, the Cloud Run service, the hourly
Cloud Scheduler job, the uptime check on `/readyz` with an email alert, the cron alerts
and the billing budget. It asks for two secrets with hidden input: the **Anthropic API
key** (stored as the secret `anthropic-api-key`, mounted into Cloud Run as
`ANTHROPIC_API_KEY`) and the **Google client secret**.

```sh
set -a; . deploy/.env.deploy; set +a
./deploy/deploy.sh
```

**7. HARISH: check it** (step 6):

```sh
URL=$(gcloud run services describe ReadableSTEM --project="$PROJECT_ID" --region="$REGION" \
  --format='value(status.url)')
curl -fsS "$URL/readyz"       # {"status":"ready","checks":{"database":"ok","worker":"ok","model_provider":"ok"}}
gcloud scheduler jobs run readablestem-cron --project="$PROJECT_ID" --location="$REGION"
```

Open `$URL`, sign in with your admin email, convert a two-page PDF with an equation and a
figure, download it, delete it. Then open **Monitoring > Alerting** and check the three
policies exist (`readablestem readyz failing`, `readablestem cron not running`, `readablestem cron
or purge problem`) and **Billing > Budgets** shows `readablestem monthly budget`.

**8. HARISH: add the instructors.** Sign in as admin, open **Admin**, add each email under
Allowlist. They must also be test users in item 4 while the consent screen is in Testing. With
`SIGNUP_MODE=open` (below) there is nobody to add: publish the consent screen (In production)
and anyone with a Google account can sign in; people who sign themselves up are in the open
tier, and allowing one makes them an instructor.

**9. HARISH: backups, once** (details in "Cloud SQL backups, alerts and fixes" below):

```sh
./deploy/backups.sh status        # automated backups on, newest under 36 hours old
```

Then decide the privacy wording for backups (step 5, "Backups and deleted documents").
Run the restore drill once before real documents arrive.

**10. HARISH: domain, if you want one** (steps 7 and 8). Verify the domain, create the
mapping, add the DNS records, then set `BASE_URL`, add the new redirect URI to the Google
client and re-run `./deploy/deploy.sh service`.

**11. HARISH: before you invite anyone.** From your machine, with the production settings in
the environment, `uv run readablestem ops launch-check` must list nothing (it names the draft
copy, the demo, the eval baseline, and any spend-limit warning). Put the weekly reminders
in your calendar: `./deploy/backups.sh status` and a look at the **Admin** page.

If a step fails, fix the cause and re-run the same command; nothing here is done twice.

## Before you start

- The gcloud CLI, signed in: `gcloud auth login`.
- A Google Cloud billing account (`gcloud billing accounts list` shows its ID).
- An Anthropic API key with access to the models `ANTHROPIC_MAIN_MODEL` and
  `ANTHROPIC_CHEAP_MODEL` name ("Using Claude" below), or, to use OpenAI instead, an account
  with the two models `MAIN_MODEL` and `CHEAP_MODEL` name (defaults in `config.py`).
- `openssl` (the script uses it to generate random secrets) and this repository checked
  out at the commit you want to deploy.
- Optional: a domain you control, for a URL nicer than `*.run.app`.

## 1. Create a project just for this app

A dedicated project keeps the bill, the IAM grants and the alerts about this app only,
and tearing it all down later is one command (`gcloud projects delete PROJECT_ID`).

```sh
gcloud projects create readablestem-prod --name="ReadableSTEM"
gcloud billing projects link readablestem-prod --billing-account=XXXXXX-XXXXXX-XXXXXX
```

Project IDs are global; pick another if `readablestem-prod` is taken.

## 2. Cap spend in the model provider's dashboard

For Claude, jump to "Using Claude" below; the OpenAI dashboard steps come first and stay for
anyone who deploys on OpenAI.

The app has its own daily cap (`DAILY_SPEND_CAP_USD`) and per-job caps, but the provider's
limit is the only one that survives a bug in this code. Set it before the first deploy.

1. Create an OpenAI project for the app (for example "ReadableSTEM prod") and create the API
   key inside that project, so the limit below applies to every call the app makes.
   Use a different project and key for GitHub's live eval (step 10).
2. In that project: **Project settings > Limits > Spend > Edit spend limit**. Enter a
   **Monthly spend limit** and turn on **Enforce a hard limit**.
3. Add spend alerts at lower thresholds (for example 50% and 80%) so you hear about it
   before requests start failing.

Is it a hard stop? Yes, when **Enforce a hard limit** is on. Once the project reaches the
limit, API requests fail with HTTP 429 and the code `project_spend_limit_exceeded` until
the next monthly cycle or until you raise the limit. OpenAI notes that enforcement is not
instantaneous, so recorded spend can go slightly over the amount. Without that switch the
limit only sends alerts. (Source: developers.openai.com/api/docs/guides/spend-limits,
checked 2026-10-07.)

In the app, a 429 from the provider ends up as a failed model call; the document is still
assembled with the originals kept, and the fixes that could not run are flagged.

### Using Claude (Anthropic) instead of OpenAI

`MODEL_PROVIDER=anthropic` answers every model request with the Claude API instead
(`models/anthropic_client.py`); OpenAI is then not called at all. Anthropic becomes a data
processor for the app, so the privacy page changes with the setting and
`readablestem ops launch-check` flags a deployment whose rendered page does not name Anthropic
(a handwriting reader from the other company adds that company the same way, `docs/math-readers.md`).

1. In the Anthropic Console, create a workspace for the app (for example "ReadableSTEM prod")
   and an API key inside it. **Use a workspace-scoped key.** A key that is not scoped to a
   workspace (an organization-level key) is refused with HTTP 400 "This API key is not
   scoped to a workspace" unless every request carries the workspace id. The id is
   `ANTHROPIC_WORKSPACE_ID` (`wrkspc_...`; the client sends it as the `anthropic-workspace-id`
   header). Set it only for such a key; the settings cannot tell the two kinds of key apart
   (the key text does not say), so a deployment with an organization-level key and no id
   starts, and then fails each model call with that 400 (`call:<model>:outcome:api_error`
   in the aggregates, HTTP status 400 in the log lines). The proof's one-request API check
   (`readablestem proof --live --provider anthropic`) names the missing id.
2. Cap spend in the Console: **Settings > Limits** for the workspace (a monthly spend limit)
   and usage alerts, the same two layers as step 2 above. The app's own caps still apply.
3. In `deploy/.env.deploy` set `MODEL_PROVIDER=anthropic`, leave `ANTHROPIC_API_KEY` empty
   and type it when asked (the secret is `anthropic-api-key`; `OPENAI_API_KEY` is neither
   asked for nor given to the service). Optional: `ANTHROPIC_WORKSPACE_ID`,
   `ANTHROPIC_MAIN_MODEL` and `ANTHROPIC_CHEAP_MODEL` (the defaults are in `config.py`, the
   production values in `ops/production.profile.toml`). Models without a price in
   `models/pricing.py` are refused at start-up.
4. Locally, the same names go in `.env` (`.env.example`). `Settings.check_production` asks
   for `ANTHROPIC_API_KEY` instead of `OPENAI_API_KEY` when the provider is anthropic.

Things that differ from OpenAI, all on by default and safe to leave:

- The second automated check (the Decisions API, ADR 0005) is OpenAI's and is **not used**
  with Claude: no figure note, no equation shadow, no daily canary (`DECISIONS_*` are
  ignored; the canary command still needs an OpenAI key if you run it by hand). A deployment
  on Claude therefore has one automated check fewer than one on OpenAI, and recorded
  numbers from the two are not comparable on that point.
- `claude-opus-5-5` cannot turn thinking off, and `claude-sonnet-5-5` and `claude-haiku-5-5`
  think by default; the control is `ANTHROPIC_EFFORT_MAIN` (default `medium`) and
  `ANTHROPIC_EFFORT_CHEAP` (default `low`). Thinking is billed as output, and it counts
  toward `max_tokens`, so each request asks for the step's output limit plus a
  2,048-token thinking allowance (`THINKING_ALLOWANCE_TOKENS`). Measured on the held-out
  run (2,405 Claude calls): the largest answer was 707 output tokens, 671 of them
  thinking, and none was cut off. The equation step asks for 1,024 answer tokens on
  Claude (2,048 on OpenAI, whose reasoning is counted inside the limit).
- Refusal fallback: for `claude-opus-5-5` (and `claude-sonnet-5-5`) each request asks
  Anthropic to re-run a request its safety classifiers decline on the model it recommends
  (`fallbacks: "default"`, beta header `server-side-fallback-2026-07-01`,
  `ANTHROPIC_REFUSAL_FALLBACK=false` turns it off). `claude-haiku-5-5` has no such fallback;
  a decline there is a `refused` outcome, which the app then retries on the other model as
  usual. The fallback model is billed at its own rates; the reservation uses the dearer.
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

### Spend limits

How the numbers were chosen, so they can be re-chosen. Every figure is Claude
(`claude-opus-5-5` main at effort medium, `claude-haiku-5-5` cheap at effort low, the
Decisions second check off), measured with `readablestem convert` on 1 vCPU
(`taskset -c 0`) on 2026-10-14, plus the existing development reports in
`.local/eval/claude-dev/`.

| What was measured | Result |
|---|---|
| Three development sections, 43 PDF pages, 3 runs (document task) | $0.0030-0.0047 per page; 71-89 calls, about 2 a page |
| 30 dense pages (physics 2.1 + 2.2), figures and equations, no long descriptions | $0.131, 62 calls: $0.0044 a page |
| The same with long descriptions on (the beta setting) | $0.209, 61 calls: $0.0070 a page |
| 5 table pages, tables off / on | $0.036 / $0.083: $0.0067 more per rebuilt table |
| Dense held-out pages (the held-out run) | about $0.014 a page |

`readablestem eval cost` measures these from a replay of the test corpus, by page kind and
by step, and `readablestem eval speed` the seconds and the memory (eval.md, "What a page
costs and how long it takes"). The two figures the public pages are built from,
`TYPICAL_PAGE_USD` and `DENSE_PAGE_USD` are kept in `ops/limits.py` (with the values) and are
changed only from a replay of held-out documents.

The planning rate is `PLANNING_USD_PER_PAGE` in `ops/limits.py`, a dense page's cost;
a document of the most pages one job takes (`MAX_PAGES_PER_JOB`) at that rate costs that
many times it. Worst-case reservations are `models.pricing.reservation_usd`; eight
calls are in flight at once (`MODEL_CONCURRENCY`, "Concurrency" below).

| Setting | Claude | OpenAI | Why |
|---|---|---|---|
| `MAX_USD_PER_PAGE` | **$1.00** | $0.30 | A job's cap is at most this times its pages, and holds count: a one-page job holds as many calls at once as its cap allows (seven at $0.14; four with long descriptions: "Concurrency"). $1.00 is also the most a runaway one-page job can spend |
| `MAX_USD_PER_JOB` | **$6.00** | $6.00 | A 100-page dense document is $1.50 spent plus about $1.1 held at once, so $2.6 at worst: it never reaches $6.00; a runaway stops at 4x a normal document. It was $3.00 and $2.00 when a job took 30 pages |
| `MAX_MODEL_CALLS_PER_JOB` / `_PER_PAGE` | 1200 / 80 | 1200 / 80 | Measured 2-2.7 calls a page before the model's page order. That step (on since 0.5.23) adds one call a page (none on a page the page reader builds), two when a call falls back to the other model (the held-out run: 1,013 calls for 1,013 pages), so 3-3.7 a page and about 370 calls for 100 pages: 3x room. Our own densest 100-page test document (equations, figures and tables on most pages) made 652 calls with the offline client before the step, so about 752 with it, which the old 400 would have stopped at about 53 pages. The step also runs layout a second time when an answer holds: the 100-page bench document (`scripts/bench_runtime.py`, offline client, production profile, one core, 2026-11-27) took 54.7 s and 568 MB peak with it on against 30.8 s and 523 MB with it off, the second layout run 18.8 s of the difference |
| `IMAGE_PAGES_USD_PER_PAGE` / `IMAGE_PAGES_MAX_USD_PER_JOB` | **$0.25** / **$7.50** (only with `FEATURE_IMAGE_PAGES=true`) | any | A job that asked for its scanned and handwritten pages to be converted may spend this much per page of the document, at most this per job (the main model reads a page for $0.10 to $0.13; $0.33 for the densest held-out paper's pages). At $7.50 a job (unchanged when the page limit went from 30 to 100) a fully scanned document is converted to about 55 pages at the measured $0.136 a page and stops on the cap after that ("not converted" pages, as for any budget stop); a typed 100-page document is not affected. The daily cap and the open pool still bound it |
| `FEATURE_PAGE_READER` / `PAGE_READER_MODEL` | **on from 2026-12-12 UTC** / `claude-sonnet-5-5` | refused at start-up | New in 0.5.29; on in production from 2026-12-12 UTC for typed pages with maths (a start before that day is refused: the privacy row's start). On, each typed page with maths is read by one whole-page call; with `PAGE_READER_SCANS=true` (**on from 2026-12-13 UTC**; a start before that day is refused: the privacy row `page_reader_scans`'s start) each page the image-page pass would read is too; with `PAGE_READER_NO_MATH_PAGES=true` (default off, **off in production**; a production start with it on is refused while its privacy row `page_reader_no_math` has no date) each typed page with no maths that has a table, a figure or a gap in its text layer is too. Each is one whole-page call on `PAGE_READER_MODEL` (output cap 16,000 tokens, thinking included) and each figure on it by one 400 dpi close-up; every call reserves its worst case on that model. Start-up is refused for a (model, prompt version) pair that was never measured. It went on after a blind-graded run over 11 real course PDFs: typed maths pages with a high-severity error 2 of 45 with the reader against 10 of 45 before. Scanned pages follow after OP-46 step 3 and a second run over the course PDFs: a high-severity error on 19 of 31 switched pages with the reader against 21 of 31 without (`docs/page-reader.md`) |
| `DAILY_SPEND_CAP_USD` | **$10** (set by you) | any | One instructor converting the full quota of 300 pages is 300 x $0.015 = $4.50, plus the calls in flight (two instances x $1.1) = $6.70. Two of them reach the cap, so the cap, not the quota, is the bound on a busy day |
| `PER_USER_DAILY_PAGE_QUOTA` | **300** (set by you) | any | Three full-size (100-page) documents a day each; a course week of lecture notes |
| `SIGNUP_MODE` | `allowlist` (default), **`open`** for a beta anyone can try | any | See "Open sign-up" below |
| `OPEN_TIER_DAILY_PAGE_QUOTA` / `OPEN_TIER_DAILY_REREADS` | **150** / **30** | any | A new account can convert one full-size (100-page) document and a shorter one, or several handouts, and read 30 marked regions a day. At $0.015 a page, 150 pages is $2.25: two accounts at their quota would use the pool below |
| `MAX_NEW_ACCOUNTS_PER_DAY` | **100** | any | 100 accounts x 150 pages x $0.015 is $225 if every one used its quota, far more than the pool pays for: the pool, not the count, is the bound on money |
| `OPEN_TIER_DAILY_SPEND_CAP_USD` | **$4** | any | Inside `DAILY_SPEND_CAP_USD`; about 260 dense pages a day for all new accounts together, or about 725 pages at the measured median of $0.0055 a page (`eval cost`, 2026-11); pages dense with equations use more of it, and `/limits` says so. The value is not in `ops/production.profile.toml` (it is listed there as an operations setting, never valued), and the live value was not read: $4 is the code default |

If you set `MAX_USD_PER_PAGE`/`MAX_USD_PER_JOB` yourself, they apply to whichever provider
is selected. The worst case for the day: $10 a day is $300 a month; the Anthropic
workspace limit ($100, checklist item 3) is the hard stop above that. A realistic month for
3-5 instructors converting a few documents a week is under $15.

**Open sign-up.** With `SIGNUP_MODE=open` accounts that signed themselves up (the open tier)
get the lower daily limits above and draw on `OPEN_TIER_DAILY_SPEND_CAP_USD`, a pool that is a
share of `DAILY_SPEND_CAP_USD` and not extra money: the day can never pass the cap, and
strangers can take at most the pool from the instructors' budget. When the pool is spent,
uploads from new accounts are paused until midnight UTC and invited people are not affected.
`readablestem ops launch-check` warns about a pool larger than the daily cap, smaller than one
call, or a new-account page quota above the invited one. The provider's monthly workspace limit
stays the hard stop. The settings are optional in `deploy/deploy.env.example`; `deploy.sh` passes
them on to the service when they are set.

`Settings.check_production` refuses to start (and `deploy.sh` stops before touching
anything) when a number cannot work for the provider: a page or job cap below one call's
reservation, or a daily cap below `MODEL_CONCURRENCY` calls held at once. `readablestem ops
launch-check` lists the softer problems too: a job cap a normal document comes near or a runaway would run far past (over
25x), a daily cap under one job's cap or one user's quota, a quota (an invited one or a new account's) under one full-size
document. Turning on `FEATURE_TABLES` makes the reservation $0.53 a call. The check (`ops/limits.py`) then
refuses a `MAX_USD_PER_PAGE` under $0.53 and warns about a `MAX_USD_PER_JOB` under $5.71, a
100-page document's $1.50 spent plus eight calls held at once ($4.21); checked 2026-11-03 by
running `python -m readablestem.ops.limits` with tables on: $5.70 gives one warning, $5.71 and the default $6.00 none. Before the page limit was raised the figure was $4.66 (a 30-page document), checked 2026-10-21. An earlier version of this
page said $2.60: that was wrong. With tables on, `MAX_USD_PER_PAGE=2.20` (a one-page job
then holds four calls at once; $0.53 would make its table and equation steps run one after
another; the Claude default $1.00 holds one) and `MAX_USD_PER_JOB` the default $6.00 (the old 4.70 is below $5.71, so it must be changed or unset); the daily cap of $10 stays and the quota is 300 pages.

To measure again: `uv run --env-file .env readablestem convert FILE.pdf --out out.html
--max-usd 1.5`. Without `--concurrency` the command runs as many steps at once as the cap
can hold; with one given, a small `--max-usd` stops a Claude run early, because the calls
in flight each hold a reservation against it (use at least $1, or `--concurrency 1`).

#### Concurrency

`MODEL_CONCURRENCY` (default 8, 1 to 16) is how many equation, figure and table steps of
one conversion run at once. Model calls are I/O-bound, so a dense document's model phase
is roughly 1/concurrency of the summed call latencies: with 82 calls of about 1.5 s
(offline client, simulated latency; `scripts/bench_runtime.py convert`, docs/development.md
"Benchmarks") a 12-page document took 35.3 s at 4 (the old default) and 19.3 s at 8, the
model phase 32.0 s and 17.3 s. Three things keep 8 safe:

- *Spend.* Every step holds its worst-case reservation while its request is out, and a
  refused reservation stops all model work of the job. The worker therefore passes
  `ops.limits.affordable_concurrency`: `MODEL_CONCURRENCY`, or fewer when the money left
  for the job (its cap minus what earlier attempts spent) or for the day could not hold
  that many reservations. A one-page job on Claude ($1.00 cap, $0.14 a call) runs seven;
  one with long descriptions runs four. The caps themselves are unchanged. The convert
  command does the same for `--max-usd`.
- *Rate limits.* A 429 is retried after the provider's `retry-after` (as before, at most
  `MODEL_MAX_RETRIES` times), and now also pauses every other request of the process for
  that long (`models.base.RateGate`, one per provider), so seven steps do not each send into
  the same limit and spend a retry. Raise your Anthropic tier, or set `MODEL_CONCURRENCY`
  lower, if the logs show `model_call_retry` with status 429 often.
- *CPU and memory.* The steps only wait on the network; layout, cropping and assembly are
  on one thread, so eight in flight add no CPU use to speak of.

### Content features

`deploy/.env.deploy` sets the switches, and `deploy.sh` writes them into the service. A
redeploy replaces the service's variables, so a value set by hand in the console is lost
at the next deploy: put it in the file. Choices for the beta, and why:

| Setting | Beta | Why |
|---|---|---|
| `FEATURE_LONG_DESCRIPTIONS` | on | Long descriptions and data tables for charts are what a blind student needs from a figure. Cost: figures about twice as dear ($0.13 to $0.21 for 30 pages) and one more review decision per such figure |
| `FEATURE_NOTATION_MEMORY` | on | A course's second chapter reads its notation hints. It stores course names and notation; the privacy page says so (`launch-check` verifies) |
| `FEATURE_TABLES` | **on** | The owner's decision of 2026-10-21 (docs/tables.md, "The decision"). Off, a table stays an image with a required decision and its formulas are lost. On: real `<table>` for $0.007 each, but the worst-case reservation rises to $0.53 a call, so the page cap must be at least $0.53 and the job cap at least $5.71 (the Claude defaults, $1.00 and $6.00, pass; `deploy/deploy.env.example` sets `MAX_USD_PER_PAGE=2.20`, which lets a one-page job hold four calls at once). Known: tables of unruled lists and of long wrapped text are missed (real-document recall 0.56), which stay as they were with the flag off |
| `FEATURE_COLOUR` | off | No eval has turned it on |
| Everything else | Railway only | `deploy.sh` passes only the switches in this table. The settings added later (`FEATURE_IMAGE_PAGES`, `EQUATION_FILE_FACTS`, `TABLE_FILE_FACTS`, `FIGURE_LABELS_ALWAYS`, `FEATURE_LATEX_SOURCE`, `FEATURE_BEAMER_SOURCE`, `FEATURE_BATCH_ZIP`) are not in the script's list, so a Cloud Run deployment runs with their code defaults (all off). Which are on in production: the production profile, `src/readablestem/ops/production.profile.toml` |
| `DECISIONS_*` | off with Claude | The Decisions API is OpenAI's. With `MODEL_PROVIDER=anthropic` the script writes the three switches as `false`; the app ignores them for that provider either way |
| `FEEDBACK_URL` | empty | The footer then links to an email to `CONTACT_EMAIL`. A form service is a new data processor; name it on the privacy page first |

Flip a switch by editing the file and running `./deploy/deploy.sh service`.

### Layout and the first job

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

### Sizing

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

- **CPU**: about 20 CPU-seconds for a 30-page document, whichever way `FEATURE_TABLES` is
  set (the table model runs either way; the flag only adds model calls). With a real model
  the conversion waits on the API about half the time (CPU 43% busy), so **1 vCPU** is
  right: a second would help only a second concurrent job, which one instance never runs.
- **Memory**: one conversion peaks near 0.5 GB including the web app. **1 GiB** leaves room
  for a 20 MB upload (held a few times over while it is parsed). 512 MiB would be too tight.
- **Speed**: 1.4-1.7 s a page on Claude, so a 30-page document is done in about a minute.
  Pages stay responsive meanwhile: a job page answered in 10 ms (median) and 155 ms (worst)
  while a 30-page conversion ran on the single CPU.
- **Concurrency** `20` requests per instance is far above need; nothing is CPU bound in a
  request. `--max-instances=2` keeps database connections under db-f1-micro's 25 (each
  instance pools up to 10: 5 plus 5 overflow), and a second instance would only take pages, not a job.
- **Request timeout** `300` seconds: it covers the upload request (a 20 MB file on a slow
  link) and every page; the conversion runs on the worker thread, which a request timeout
  does not stop. It was 900.
- **Worker**: one job at a time per instance; the model steps inside it run 8 at once
  (`MODEL_CONCURRENCY`, "Concurrency" above; fewer when the job's caps could not hold that many
  reservations; the CPU is not the limit).
  `WORKER_POLL_S=2`. The job time limit is 180 s plus 30 s a page (18 minutes for 30
  pages: 20x the measurement); it was 300 s plus 90 s a page. A job claimed again after a
  crash counts an attempt; three attempts end in `lease_expired`. On SIGTERM the worker
  stops claiming at once and ends the running job's lease and gives its attempt back, so the
  other instance (or the new revision) picks it up without waiting two minutes, and deploys
  do not use up the job's attempts. A job given back reads "Restarting" while it waits, and is
  given back at most 3 times for each try (`jobs.given_back`): after that a stop counts as a lost
  attempt, so a job that gets every worker stopped still ends in `lease_expired`.
- Cloud Run settings: `CPU=1 MEMORY=1Gi MIN_INSTANCES=1 MAX_INSTANCES=2 CONCURRENCY=20
  REQUEST_TIMEOUT=300`, all overridable in `deploy/.env.deploy`; CPU always allocated
  (`--no-cpu-throttling`), because the worker thread runs between requests.

### Word and PowerPoint uploads (T3-30)

The upload form takes `.docx` and `.pptx` files only where LibreOffice is installed.
The production image does **not** include it: it adds a few hundred megabytes, and about
300 MB of memory while a file converts, on top of the 0.5 GB above, which is too much for
`MEMORY=1Gi` with a second job's upload in memory. To turn it on:

1. Build the image with LibreOffice: `docker build --build-arg INSTALL_LIBREOFFICE=true .`
   (or change the `ARG INSTALL_LIBREOFFICE` default in the Dockerfile to `true`:
   `gcloud builds submit --tag`, which `deploy/deploy.sh` uses, cannot pass build arguments).
   It installs the Writer and Impress components without the graphical interface, and three
   metric-compatible fonts (Carlito for Calibri, Caladea for Cambria, Liberation).
2. Set `MEMORY=2Gi` in `deploy/.env.deploy`.
3. Read the privacy page's new line (it appears when the form takes these files).

With no LibreOffice in the image nothing else changes: the form takes PDFs only and a Word
file is refused with a message that says to save it as a PDF. `OFFICE_INPUT_ENABLED=false`
turns it off where it is installed. One conversion runs at a time per instance.

## 3. Create the Google sign-in client

1. In the Cloud console for the new project, open **Google Auth Platform**. Under
   **Branding** set the app name and support email; under **Audience** choose
   **External** and leave it in **Testing**, then add each beta instructor as a test
   user. With `SIGNUP_MODE=allowlist` only allowlisted accounts can use the app anyway
   (`readablestem users allow`); with `open` anyone who signs in can, so publish the consent
   screen when you open sign-up.
2. **Clients > Create client**, application type **Web application**.
3. **Authorized redirect URIs**: add the service's own URL,
   `https://readablestem-PROJECT_NUMBER.REGION.run.app/auth/callback` (Cloud Run's
   predictable URL; `gcloud projects describe PROJECT_ID --format='value(projectNumber)'`
   gives the number), and `https://readablestem.com/auth/callback` once the domain is mapped.
   Google requires https (only localhost may use http), an exact match, and no
   wildcards. For local development add `http://localhost:8000/auth/callback`.
4. Copy the **client ID** (goes in `GOOGLE_CLIENT_ID`) and the **client secret** (you
   type it at the script's hidden prompt; it is stored in Secret Manager only).

The app always sends `redirect_uri = BASE_URL + /auth/callback`, and keeps the sign-in
state in a cookie on the host it was started from. So sign-in only works on the host
`BASE_URL` names: registering a second URI does not let you sign in at another host.

## 3b. Optional: create the Microsoft sign-in app (Entra ID)

With this, instructors sign in with their university account ("Sign in with your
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
   `https://readablestem-PROJECT_NUMBER.REGION.run.app/auth/microsoft/callback`, and
   `https://YOUR_DOMAIN/auth/microsoft/callback` if you will map a domain (step 7), and
   for local development `http://localhost:8000/auth/microsoft/callback` (Microsoft
   allows http only for localhost). The app sends `BASE_URL + /auth/microsoft/callback`;
   as for Google, sign-in only works on the `BASE_URL` host.
5. **ID tokens: nothing to check.** Leave both boxes under **Implicit grant and hybrid
   flows** unchecked. The app uses the authorisation code flow with PKCE, and the ID token
   comes back from the token request, not through the browser.
6. **Certificates & secrets > Client secrets > New client secret.** Pick an expiry (at
   most 24 months; Microsoft recommends under 12) and write the date in your calendar:
   on that day Microsoft sign-in stops until you rotate it ("Rotate a secret", below,
   with the secret name `ms-client-secret`). Copy the **Value** (not the Secret ID); it
   is shown once. You type it at the deploy script's hidden prompt. Microsoft recommends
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
   the ids, comma-separated, in `MS_ALLOWED_TENANTS` (step 4). People still have to be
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

## 4. Fill in the settings

```sh
cp deploy/deploy.env.example deploy/.env.deploy   # git-ignored by the .env.* rule
$EDITOR deploy/.env.deploy
```

Required: `PROJECT_ID`, `REGION`, `BASE_URL`, `DAILY_SPEND_CAP_USD`,
`PER_USER_DAILY_PAGE_QUOTA`, `GOOGLE_CLIENT_ID`, `CONTACT_EMAIL`, `ADMIN_EMAILS`,
`ALERT_EMAIL`, and `BILLING_ACCOUNT_ID` (or `SKIP_BUDGET=true`). Set `MODEL_PROVIDER` (the
example file says `anthropic`). Leave `ANTHROPIC_API_KEY` (or `OPENAI_API_KEY`, only when
the provider is openai) and `GOOGLE_CLIENT_SECRET` empty and type them when asked. The
example also carries the content-feature switches ("Content features"), the optional dollar
caps, `ANTHROPIC_WORKSPACE_ID` and the Cloud Run sizing ("Sizing").

Optional, for Microsoft sign-in (step 3b): `MS_CLIENT_ID` and `MS_ALLOWED_TENANTS` (the
directory ids, comma-separated; the script checks they look like ids). Leave
`MS_CLIENT_SECRET` empty and type it when asked. With `MS_CLIENT_ID` empty the service
offers Google only, as before.

`BASE_URL` for the first deploy: the service's own URL,
`https://readablestem-PROJECT_NUMBER.REGION.run.app`. A custom domain is not serving until
step 7 (DNS and the managed certificate can take up to a day), and sign-in only works on
the `BASE_URL` host (step 3), so start with the run.app URL, check everything there
(step 6), and switch `BASE_URL` to the domain in step 8. Without a custom domain, keep
the run.app URL.

Region: if you want Cloud Run's own domain mapping (step 7), choose one of the regions
that support it: asia-east1, asia-northeast1, asia-southeast1, europe-north1,
europe-west1, europe-west4, us-central1, us-east1, us-east4, us-west1.

## 5. Run the deploy

```sh
set -a; . deploy/.env.deploy; set +a
./deploy/deploy.sh
```

Before any step, the script runs the same spend-limit check the app makes at start-up
(`python -m readablestem.ops.limits`, through `uv`) and stops if a number cannot work for the
provider. The first run takes 15-20 minutes, most of it creating the Cloud SQL instance. The steps,
in order (run any subset with `./deploy/deploy.sh STEP ...`):

| Step | What it does |
|---|---|
| `apis` | Enables Cloud Run, Artifact Registry, Cloud Build, Compute, Secret Manager, Cloud SQL Admin, Cloud Scheduler, Monitoring, Billing Budgets and IAM |
| `iam` | Creates the `readablestem-run` service account (Cloud SQL client, secret accessor); gives the build account `roles/cloudbuild.builds.builder` |
| `registry` | Creates the Docker repository in Artifact Registry |
| `build` | `gcloud builds submit --tag ...`: Cloud Build builds the `Dockerfile` (tag = git commit). This runs a plain `docker build` in Cloud Build's docker 20.10 image, which may use the legacy builder, so the Dockerfile uses no BuildKit-only syntax (`tests/test_ops_repo.py` checks) |
| `database` | Cloud SQL Postgres 16, `db-f1-micro`, Enterprise edition (shared-core tiers need it; Postgres 16+ defaults to Enterprise Plus); database `a11y`. Daily backups, of which only `SQL_RETAINED_BACKUPS` (default 1) are kept, and no point-in-time recovery (see "Backups and deleted documents" below). An existing instance is patched down to that count. Skipped with `DB_MODE=external` |
| `secrets` | `anthropic-api-key` (or `openai-api-key`; prompted), `google-client-secret` (prompted), `session-secret`, `cron-token` (random), `database-url` (built from a random database password, or your external URL), and `ms-client-secret` (prompted) only when `MS_CLIENT_ID` is set. Existing secrets are kept |
| `migrate` | Cloud Run job `readablestem-migrate` runs `readablestem db upgrade`, and waits for it |
| `service` | `gcloud run deploy` with `--cpu=1 --memory=1Gi --min-instances=1 --max-instances=2 --no-cpu-throttling --concurrency=20 --timeout=300` (each from `deploy.env`; "Sizing"), a `/healthz` startup probe, the env vars (including the content-feature switches) and the five secrets (six with Microsoft sign-in) |
| `cron` | Cloud Scheduler job `readablestem-cron`: hourly POST to `/internal/cron/aggregate-and-purge` with the `X-Cron-Token` header |
| `monitoring` | Email notification channel; uptime check on `/readyz` (database, worker, model provider) every 5 minutes with an alert; three log-based metrics and two alert policies for the hourly cron: no `cron_done` for 2 hours, and any `cron_refused`, `aggregate_failed`, purge-backstop line or failed Cloud Scheduler attempt |
| `budget` | Monthly billing budget (`BUDGET_USD`, default 90) with alerts at 50%, 90%, 100% and forecast 100%. Needs `BILLING_ACCOUNT_ID`; the script stops unless it is set or `SKIP_BUDGET=true` |

Why these Cloud Run settings: the worker thread that converts PDFs lives in the web
process, so one instance is always up and its CPU stays allocated between requests;
`--max-instances=2` bounds both cost and database connections. On db-f1-micro Postgres
allows 25 connections, which two instances at the default pool size come close to; see
"Cloud SQL backups, alerts and fixes" below before raising the instance count.

### Backups and deleted documents

Uploaded PDFs, results and filenames live in the database, so every backup holds the
documents that existed when it ran. Retention deletes a document from the live database
on time, but a backup taken before that keeps it until the backup itself is deleted.
Cloud SQL keeps 7 daily backups by default, which would stretch the app's "deleted after
`RETENTION_HOURS`" to about a week. The script keeps one (`SQL_RETAINED_BACKUPS=1`): a
deleted document can then remain in that backup for up to about a day after the purge
(until the next daily backup replaces it), and a restore can still go back one day.
Point-in-time recovery stays off (the gcloud default for the Enterprise edition): its
transaction logs would keep deleted documents for days as well.

Decided for Railway (docs/deploy-railway.md, decision 1): daily backups kept about 6 days, and
the privacy page says a deleted document can remain in a backup for up to about a week. For
Cloud SQL, either keep one backup and say so ("deleted documents can remain in a database backup for up to one more
day"), or set `SQL_RETAINED_BACKUPS` higher and state that window, or turn automated
backups off for the beta (`gcloud sql instances patch readablestem-db --no-backup`) and keep
the current wording. The privacy page today promises deletion after `RETENTION_HOURS`
without mentioning backups.

Recommendation for the beta: keep the default (one daily backup, no point-in-time
recovery) and say so on the privacy page. What would be lost in a disaster is small and
mostly rebuildable: the allowlist, courses and notation, and the content-free counts;
documents are gone after a day by design, and an instructor can upload again. How to
check the backup, take an extra one and prove a restore works is in
"Cloud SQL backups, alerts and fixes" below.

With `DB_MODE=external`, the same applies to your provider's backups.

Secrets never appear in the script's output. Two caveats: the generated database
password is passed to `gcloud sql users create` as an argument (gcloud has no stdin
option for it), so it is briefly visible in your machine's process list; and the cron
token is stored in the Cloud Scheduler job's header, readable by project viewers.

## 6. Check it

```sh
URL=$(gcloud run services describe ReadableSTEM --project="$PROJECT_ID" --region="$REGION" \
  --format='value(status.url)')
curl -fsS "$URL/healthz"    # the process and the database answer
curl -fsS "$URL/readyz"     # ready: database, worker thread alive, model provider configured
gcloud scheduler jobs run readablestem-cron --project="$PROJECT_ID" --location="$REGION"
```

Then sign in at `$URL` (the same host as `BASE_URL`) with an admin email and convert a
small PDF.

## 7. Map the custom domain

Cloud Run offers three ways; for a 3-5 instructor beta the first is enough:

- **Cloud Run domain mapping**: free and simple, but in Preview ("not production-ready"
  per the Cloud Run docs) and only in the regions listed in step 4.
- **Global external Application Load Balancer**: the recommended production option
  (custom certificates, Cloud Armor, CDN), with a monthly cost of its own.
- **Firebase Hosting** in front of the service.

With domain mapping:

```sh
gcloud domains verify readablestem.com   # once per domain; opens Search Console
gcloud beta run domain-mappings create --service=readablestem --domain=readablestem.com \
  --region="$REGION" --project="$PROJECT_ID"
gcloud beta run domain-mappings describe --domain=readablestem.com \
  --region="$REGION" --project="$PROJECT_ID"
```

Add the DNS records listed under `resourceRecords` at your DNS provider. The managed
certificate can take a while to issue after DNS resolves. When
`https://readablestem.com/readyz` answers, set `UPTIME_HOST=readablestem.com` and
re-run `./deploy/deploy.sh monitoring` (it adds a check only if none exists; delete the
old one in **Monitoring > Uptime checks** first, or keep both).

## 8. Point sign-in at the domain

Once `https://readablestem.com/readyz` answers: confirm
`https://readablestem.com/auth/callback` is in the client's authorized redirect URIs
(step 3), and `https://readablestem.com/auth/microsoft/callback` in the Entra app's
(step 3b) if you use it; set `BASE_URL=https://readablestem.com` in
`deploy/.env.deploy` and re-run `./deploy/deploy.sh service`. Sign in again at the domain
(sessions are per host). You can remove the `run.app` redirect URIs afterwards.

## 9. Budget alert

Set `BILLING_ACCOUNT_ID` and re-run `./deploy/deploy.sh budget`. A Cloud Billing budget
only sends alerts; it never stops spending. The hard stops are the model provider's
workspace or project limit (step 2) and the app's own caps. The budget covers Google Cloud
only: Anthropic and OpenAI bill separately (their own alerts, step 2).

### What it costs

Estimates from list prices for us-central1 (October 2026), for the setup above. Check
them in the Google Cloud pricing calculator before relying on them. TODO(Harish): confirm
the numbers for your region and set `BUDGET_USD` (default 90, about 1.5x the fixed cost,
so the alert fires only when something unusual happens).

| Item | How it is billed | About per month |
|---|---|---|
| Cloud Run, 1 vCPU always allocated (`--min-instances=1 --no-cpu-throttling`) | 2,592,000 vCPU-s x $0.000018, minus 240,000 free | $42 |
| Cloud Run, 1 GiB memory | 2,592,000 GiB-s x $0.000002, minus 450,000 free | $4 |
| Cloud SQL `db-f1-micro`, 10 GB SSD, one backup | instance hours plus storage | $9-10 |
| Artifact Registry, Secret Manager, Scheduler, Monitoring, Logging | mostly inside free tiers | under $2 |
| **Fixed total** | before any conversions | **about $57** |
| Claude | per conversion; capped by `DAILY_SPEND_CAP_USD` (at most 30x it a month) | measured $0.0044 per PDF page, $0.0070 with long descriptions, about $0.014 on dense held-out pages ("Spend limits"); OpenAI measured $0.0037 |

A second instance (`--max-instances=2`) only runs, and costs, under load.

## 10. GitHub settings

- **Uptime from outside Google**: repository variable `LIVE_URL` (Settings > Secrets
  and variables > Actions > Variables) = `https://readablestem.com`. The weekly
  `uptime.yml` workflow then fetches `/readyz` every 5 minutes, and `/healthz/ops` and `/demo`
  every 3 hours, and fails (GitHub emails you) if one does not answer 2xx (`/healthz/ops` is
  503 until the hourly cron and the daily backup have both reported). In a public repository GitHub disables scheduled
  workflows after 60 days without activity; re-enable it from the Actions tab.
- **Live eval**: repository secret `ANTHROPIC_API_KEY`, from a separate Anthropic workspace
  with its own small hard limit (the weekly run spends at most $2.95, about $0.70 expected).
  `eval-live.yml` runs weekly and by hand; without the secret a scheduled run skips with a
  notice. Each task has its own `--max-usd` (`docs/eval.md`, "Weekly live run").

## Before the first real users

This list was written for the first deploy on Google Cloud and was not run there; the beta is live on
Railway (deploy-railway.md). It applies if you deploy on Cloud Run. In order:

1. Run `make ci-local` and push the commit as a pull request so every CI job (static and pytest
   on 3.12 and 3.14, postgres, browser, docker, eval-gate, secret scan) runs on it once.
2. Set the model provider's hard monthly limit (step 2) before the first deploy.
3. Deploy once to a throwaway staging project (`./deploy/deploy.sh`, all steps), sign in
   at the run.app URL, convert one PDF, run the cron by hand and check the three alert
   policies exist (Monitoring > Alerting). Then delete that project.
4. Choose and verify the domain early: domain mapping (step 7) waits on DNS and the
   managed certificate.
5. Decide the backup window and the privacy wording (see "Backups and deleted
   documents"), write the known-limits page, and remove the "Draft" notes:
   `readablestem ops launch-check` lists what is still unfinished.
6. If you offer Microsoft sign-in: register the app (step 3b), get admin consent from
   each university's IT team, sign in once with a university account at the run.app
   URL, and add Microsoft sign-in to the privacy notice ("Your account": what Microsoft
   sends, the directory id, and that the account's id is kept to recognize it).
   `readablestem ops launch-check` run with the production settings lists the privacy
   notice until it mentions Microsoft. The notice should also say that the Google
   account's id is now kept with the account.

## Ship a new version

If the change alters how the public demo page or the student page looks, take the landing
page's picture again first (`PYTHONPATH=tests uv run python scripts/hero_screenshot.py`, which
writes `web/static/hero/product.png`), look at it, and commit it with the change. No test
compares the picture with the page, so nothing else tells you it is out of date.

Commit, then:

```sh
set -a; . deploy/.env.deploy; set +a
./deploy/deploy.sh build migrate service
```

The image tag is the git commit (with `-dirty-<time>` if the tree has uncommitted
changes). Cloud Run sends all traffic to the new revision once its startup probe passes.

## Roll back

Code:

```sh
gcloud run revisions list --service=readablestem --region="$REGION" --project="$PROJECT_ID"
gcloud run services update-traffic ReadableSTEM --region="$REGION" --project="$PROJECT_ID" \
  --to-revisions=readablestem-00012-abc=100
```

Traffic stays pinned to that revision until you run `update-traffic --to-latest` (or
deploy again and then run it). To redeploy an older image instead, run
`IMAGE_TAG=<commit> ./deploy/deploy.sh service`.

Database: migrations only go forward. An older revision starts against a schema that a
newer release migrated (it does not know that revision, logs `schema_ahead` and carries
on), so traffic rollback works as long as migrations are additive; it refuses only a
schema that is behind its own code. A release whose migration removes or renames
something cannot be rolled back by traffic alone: the old code would fail on the missing
column. So write migrations in two releases (add the new thing, ship code that uses it,
remove the old thing later), and treat rolling back past a destructive migration as a
backup restore (or a forward fix).

Stored results are the other limit. A release reads the results that earlier releases stored,
not always the ones a later release stores. A newer release can store a value the older code
does not know: an element or fix kind, a notice code, a link kind, a run kind, a block role or a
source origin. The older release then does one of two things with it. It ignores it (a role it
has no word for loads as a plain paragraph), or it refuses to load the result, and the job page
and the review screens of that document answer 500 until traffic goes forward again (the download
still works). Which of the two a release does is written beside the value where it is
introduced, in the comments of `pipeline/run.py` that go with `PIPELINE_VERSION`. The
changelog has each release's changes, not this limit.

So the rule for a rollback is: roll back across a release that adds such a value only before the
first document has been converted, or converted again, by the newer release. After that, fix
forward. A rollback across releases that add only values the older code ignores or reads
safely is safe at any time; what a reviewer loses is the words of the newest check lines until
traffic goes forward again. Before you roll back, read the changelog entries of the releases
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
for everything else. From 0.5.30, roll back to 0.5.29 only before the first "Read again" on a
scanned page's display and the first page the page reader reads: either can store an other
reading by "page_reader", which 0.5.29 refuses. From 0.5.31, roll back to 0.5.30 only before the
first reader page with a layer note (the text-layer check's note, a new note kind that 0.5.30
refuses; it is made when the check puts words back on a page the page reader built); after that,
fix forward. A roll-back to 0.5.30 shows a transcription's program code as plain paragraphs, its
fences as written and its indentation lost, in any page or export it makes again: readable, not
laid out as code. 0.5.32 and 0.5.33 store nothing new: roll back to 0.5.31 freely. 0.5.34 stores two check codes that 0.5.33 does not classify (`picture_writing_lost`, `values_printed_unchecked`). 0.5.33 fails closed on an unclassified code (`triage.asks` asks and logs an error) and keeps a stored `review="required"`, so a stored lost-writing decision stays asked and no decision is lost; a stored `values_printed_unchecked` note (optional on 0.5.34) may read as asking wherever 0.5.33 runs `asks` on stored checks, with an error logged each time. Rolling back to 0.5.33 is allowed: the cost is extra required cards for the chart figures that hold the note, and log noise; fix forward if that matters. The tables and data tables 0.5.34 wrote stay in stored results after a rollback. The later changes of 0.5.34 (one cell rule, the one outcome of a picture's copy, the `[unclear]` mark, the one shape of a lost table: no data table and the model's rows in the proposal, the layer rule's two cases, the deciding save) store no new check code and no new column: they use the codes above. From 0.5.35, roll back to 0.5.34 only before the first document with a printed table of contents is converted: an entry that ends in its page number stores that number as a run of a new kind (`page`), and 0.5.34 refuses to load a result that holds one; after that, fix forward. Nothing else 0.5.35 stores with the production settings is new (a stored result with `page_checks`, a `page_math` summary or `witness_*` fields still loads at 0.5.35; the fields are ignored). With `PAGE_READER_NO_MATH_PAGES` on (off in production), a result carries `page_routes` rows of route `r3` that 0.5.34 refuses to load: do not roll back to 0.5.34 after the first such result; fix forward.

If data has to come back, restore a backup (this overwrites the instance's current
data):

```sh
gcloud sql backups list --filter=instance:readablestem-db --project="$PROJECT_ID"
gcloud sql backups restore BACKUP_ID --restore-instance=readablestem-db --project="$PROJECT_ID"
```

Only `SQL_RETAINED_BACKUPS` backups exist (one by default), so a restore goes back at
most that many days. A restore also brings back documents that retention had already
deleted; run
`gcloud scheduler jobs run readablestem-cron --location="$REGION"` right after so they are
purged again.

Secrets: every secret keeps its old versions. To go back to version 3 of the Anthropic key:

```sh
gcloud run services update ReadableSTEM --region="$REGION" --project="$PROJECT_ID" \
  --update-secrets=ANTHROPIC_API_KEY=anthropic-api-key:3
```

## Rotate a secret

The model key is the secret `anthropic-api-key` (`openai-api-key` with OpenAI).

```sh
read -rs VALUE            # paste the new value; nothing is echoed
printf '%s' "$VALUE" | gcloud secrets versions add anthropic-api-key \
  --project="$PROJECT_ID" --data-file=-
unset VALUE
./deploy/deploy.sh service      # new instances read :latest at start
```

For `cron-token`, also run `./deploy/deploy.sh cron` so the scheduler sends the new
value. For `ms-client-secret`, make the new secret in the Entra app first (step 3b,
item 6), add it as a version, deploy, check a Microsoft sign-in, then delete the old
secret in the Entra app. For `database-url`, change the user's password first
(`gcloud sql users set-password a11y --instance=readablestem-db --prompt-for-password`),
then add the new URL as a version.

## Cloud SQL backups, alerts and fixes (Cloud Run path)

Production runs on Railway, where [operations.md](operations.md) ("Backups and restore") and
[deploy-railway.md](deploy-railway.md) apply. This section is what `deploy/deploy.sh` sets up
on Google Cloud and how to use it.

**Alerts the script creates.** Cloud Monitoring checks `/readyz` every 5 minutes and emails
`ALERT_EMAIL` when the database, the worker thread or the model provider setting is not ok for
10 minutes. Log-based alerts email it when there is no `cron_done` for 2 hours, or on any
`cron_refused`, `aggregate_failed`, `purge_backstop_deleted`, `purge_backstop_failed` or failed
Cloud Scheduler attempt. The scheduler calls `POST /internal/cron/aggregate-and-purge` hourly;
that route also runs the daily canaries (operations.md, "Decisions canary"). Run it by hand with
`gcloud scheduler jobs run readablestem-cron --location="$REGION" --project="$PROJECT_ID"`.
Log queries: Logs Explorer with `resource.type="cloud_run_revision"` and
`jsonPayload.message="..."` for the event names in operations.md.

| Symptom | Look at | Usual fix |
|---|---|---|
| Uptime alert email | `severity>=WARNING` logs; `gcloud run revisions list` | Roll back traffic to the last good revision ("Roll back") |
| `/readyz` shows `worker: stalled` or `stopped` | `worker_loop_error`, `lease_refresh_failed` in the logs | Deploy a new revision (`./deploy/deploy.sh service`) or `gcloud run services update ReadableSTEM --region="$REGION" --project="$PROJECT_ID" --update-env-vars=RESTARTED_AT=$(date +%s)`; the running job's lease expires and it is requeued |
| `/readyz` shows `model_provider: no_key` | The `anthropic-api-key` secret has a version and the service reads `:latest` | Add the secret version and redeploy |
| "cron not running" or "cron or purge problem" alert | `jsonPayload.message=("cron_done" OR "cron_refused" OR "aggregate_failed" OR "purge_backstop_deleted")`; Cloud Scheduler > job history | The worker's backstop keeps purging meanwhile; fix the scheduler anyway |
| Cron returns 403 | `cron_refused` in logs | The scheduler's token differs from the secret, usually after a rotation: `./deploy/deploy.sh cron` |
| Too many connections | Cloud SQL connection count (25 on db-f1-micro) | Each instance pools up to 10 connections (5 plus 5 overflow) and two instances can reach 20 of the 25: keep `--max-instances=2` (not more) or move to `db-g1-small` (50) |

The `decisions_canary_drift` ERROR line has no alert policy. To be emailed, add it to the
`$SERVICE-cron-problems` log metric in `deploy/deploy.sh`, or give it a policy of its own.

**What the deploy sets up.** Cloud SQL's automated backup, daily at 08:00 UTC, of which
`SQL_RETAINED_BACKUPS` (1) is kept, and no point-in-time recovery. That is deliberate:
every backup holds the documents present when it ran, so keeping seven would stretch
"deleted after 24 hours" to a week, and the transaction logs of point-in-time recovery
would do the same ("Backups and deleted documents" above). The cost is a restore
point up to a day old and no recovery to a chosen minute. If you need that, enable it on
purpose and change the privacy page: `gcloud sql instances patch readablestem-db
--enable-point-in-time-recovery --retained-transaction-log-days=3`.

**Check it weekly** (a calendar reminder is enough; exits 1 when something needs you):

```sh
set -a; . deploy/.env.deploy; set +a
./deploy/backups.sh status
```

It reports: automated backups on; the newest successful automated backup is under 36 hours
old; and no manual backup older than 7 days (a manual backup is kept until deleted, so it
outlives the retention promise). `./deploy/backups.sh list` shows every backup.

**Before a risky change** (a migration that drops or renames something, a restore):

```sh
./deploy/backups.sh now                      # one on-demand backup
# ... make the change, check it ...
gcloud sql backups delete BACKUP_ID --instance=readablestem-db --project="$PROJECT_ID"
```

**Prove a restore works (the drill; do it once before real use and after any big schema
change; it costs a few cents).** This restores the newest backup into a throwaway
instance, so the live database is never touched:

```sh
./deploy/backups.sh list                     # note the newest BACKUP_ID (status SUCCESSFUL)
gcloud sql instances create readablestem-db-drill --database-version=POSTGRES_16 \
  --edition=enterprise --tier=db-f1-micro --region="$REGION" --storage-size=10 \
  --project="$PROJECT_ID"
gcloud sql backups restore BACKUP_ID --restore-instance=readablestem-db-drill \
  --backup-instance=readablestem-db --project="$PROJECT_ID"
gcloud sql users set-password postgres --instance=readablestem-db-drill \
  --prompt-for-password --project="$PROJECT_ID"
# in a second terminal: the Cloud SQL Auth Proxy to the drill instance
cloud-sql-proxy "$PROJECT_ID:$REGION:readablestem-db-drill" --port 5433
```

then, from the checkout:

```sh
read -rs PGPW; export DATABASE_URL="postgresql+psycopg://postgres:${PGPW}@127.0.0.1:5433/a11y"; unset PGPW
uv run readablestem ops backup-check
gcloud sql instances delete readablestem-db-drill --project="$PROJECT_ID"   # when done
```

`backup-check` reads the copy and prints table names and row counts only. It exits 1 unless
the schema is at this release's migration head (`schema=head`; `ahead` means a newer
release migrated it, fine for a rollback), every table exists, and at least one admin can
sign in. It also prints the age of the newest job and the newest spend day, which should
match the day the backup was taken.

**Restoring for real.** To go back to a backup in place (this overwrites the instance):

```sh
gcloud sql backups restore BACKUP_ID --restore-instance=readablestem-db --project="$PROJECT_ID"
gcloud scheduler jobs run readablestem-cron --location="$REGION" --project="$PROJECT_ID"
```

Run the cron right after: the restore brings back documents that retention had already
deleted, and the purge removes them again. Then `uv run readablestem ops backup-check`
against the instance (through the proxy) and a sign-in.

## Tear down

`gcloud projects delete readablestem-prod` removes everything (after a 30-day recovery
window). Delete the Anthropic workspace's key (or the OpenAI project's), the Google sign-in client and the Entra app
registration (if any) separately.
