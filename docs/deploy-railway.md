# Deploying ReadableSTEM

How production is set up on Railway, how to change it, ship a release and roll one back, and why the
models, spend limits and sizes are what they are. Running it day to day is in
[operations.md](operations.md). Nothing in this repository deploys by itself.

```
people ── https://readablestem.com ──> Railway's edge ──> web (the app and its worker threads)
                                                           │ private network
cron (hourly, `readablestem ops cron`) ─────────────────>  Postgres
backup (daily, pg_dump) ────────────────────────────────>  Postgres; dumps on its own volume
GitHub uptime.yml ── /readyz, /healthz/ops, /demo ──> readablestem.com
```

Another host works too: it needs the image built from the `Dockerfile`, a Postgres, an hourly
`readablestem ops cron`, a daily backup, and the settings below.

## Services

`.railway/railway.ts` is the whole project as code. `web` and `cron` run the image of the repository's
`Dockerfile`; `backup` runs `postgres:18`. Some things there must stay as they are:

- **One replica of `web`.** Rate limits and the upload gate are per process.
- **`web` has no start command.** The image starts `tini`, which starts the app. Without `tini` nothing
  cleans up the processes a killed sandbox leaves, and a hostile document can cause that on purpose.
  After a deploy, `init_process=tini` in the sandbox part of `/admin/health` shows it is in force.
- **Only `web` has a pre-deploy command**, `readablestem db upgrade`. Two services migrating at once would race.
  If it fails, the old version keeps serving. The app never migrates itself: in production it refuses to
  start on a schema behind its code.
- **The deploy health check is `/healthz`, not `/readyz`**, so that a problem at the model provider cannot
  block a release.
- **Keep the `Dockerfile` at the root.** Railway builds from it although the builder setting says `RAILPACK`.
- **No `build.watchPatterns`.** With them `railway up` skips builds.

### Changing the infrastructure

From a checkout linked to the project (`railway link -p readablestem -e production`), with the global
`railway` program and not through `npx`:

```sh
(cd .railway && npm install)   # once in each checkout
# edit .railway/railway.ts
railway config plan            # what would change in production: read it
railway config apply           # change it
```

- An empty plan is the normal state. After a change in the dashboard, run the plan and put the change in
  the file or undo it.
- **Every variable is listed by name with `preserve()`; values stay in Railway.** A variable missing from the
  file is planned as a deletion. So name a new one in the file and apply, before you set it.
- Applying changes settings, which reach a service at its next deployment. It never ships code.
- `railway config pull --variables managed --force` rewrites the file from production. It drops the
  comments, so review the difference.

## Variables

`.env.example` and `src/readablestem/config.py` describe every setting. In production the app refuses to start, and
says why in the log, when one it needs is missing or cannot work (`Settings.check_production`).

| Set on `web` | Note |
|---|---|
| `ENV=prod`, `PORT=8080`, `BASE_URL`, `CONTACT_EMAIL`, `ADMIN_EMAILS` | The image serves on 8080 and Railway checks `$PORT`, so it must stay 8080. Sign-in works only on the host `BASE_URL` names |
| `DATABASE_URL` | `postgresql+psycopg://…` at the private host name, as a reference to the Postgres service |
| `SESSION_SECRET` | To rotate it: [security.md](security.md), "Rotating the session secret" |
| `ANTHROPIC_API_KEY` | "Using Claude" |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | "Google sign-in client" |
| `MS_CLIENT_ID`, `MS_CLIENT_SECRET`, `MS_ALLOWED_TENANTS` | All three or none: "Microsoft sign-in on Railway" |
| `DAILY_SPEND_CAP_USD`, `PER_USER_DAILY_PAGE_QUOTA` | No default: "Spend limits" |
| `TRUSTED_PROXY_HOPS=1` | See below |
| `SIGNUP_MODE` and the open-tier limits | `allowlist` by default. The limits must be in place before it says `open` |
| `INSTALL_LATEXML`, `INSTALL_LIBREOFFICE` | Read when the image is built: "What is in the image" |

`cron` holds the variables named in `appVariables` of `railway.ts`, as references to `web`. It must have the
same `RETENTION_HOURS` and `OPT_IN_RETENTION_DAYS` as `web`, or it deletes on another schedule than people were told.

**Proxies.** With only Railway's edge in front, `TRUSTED_PROXY_HOPS` is 1. A second proxy, such as
Cloudflare's, makes it 2. With a wrong value everybody shares one rate limit, or a forged header avoids it. `proxy_hops_unexpected` in the log
means more proxies than the setting says, or a forged header. To see what the edge does, send one GET of a public page
with a made-up `X-Forwarded-For` of two entries and read `forwarded_parts` on its log line: 3 means
Railway appends the real address and 1 that it replaces the header, both right; 2 means it passes the header
through, and the setting must change. This has not been read in production yet.

### Feature flags in production

`src/readablestem/ops/production.profile.toml` holds the production value of every setting that changes
behaviour, with the reason and where it was measured. `readablestem ops profile-check` compares it with the
environment. While the file says `confirmed = false`, a difference is logged as `profile_mismatch` with the
setting's name, listed on `/admin`, and the app still starts. Once it says `true`, a difference stops the start. To confirm it, read
the variables (`railway variable list -s web`), correct the file, and set it.

**Change the profile and the variable together, the variable first:**

```sh
railway variable set -s web --skip-deploys NAME=value       # the running code is not redeployed under it
railway up --service web
railway ssh -s web -- readablestem ops profile-check        # NAME must not be listed
```

Without SSH access, the start log says the same: no `profile_mismatch` line before `app_started`.

A setting that sends something new to the model provider also needs its row on the privacy page first
([security.md](security.md), "Where document data goes").

### Before `FEATURE_COURSE_GRANTS` is turned on

Course grants let an owner give a person every document of a course ([web.md](web.md), "Course grants").
While the switch is off the public pages are accurate. Before it is turned on:

1. Change the sentences that would be incomplete, or make them follow the switch as `privacy.html`'s
   section on access does (`course_grants_on`): "the people they name" in `security.html`, and the two
   sentences in `account.html` about people a document is shared with.
2. Say on the help pages what the course page says: a grant covers documents added later, taking a
   document out of the course ends it, nobody is emailed, the person must sign in with that exact
   address, and what they have read by the model counts against the owner's allowance.

## Using Claude

Every model request goes to the Claude API (`models/anthropic_client.py`). Anthropic is therefore a data
processor, and the privacy page names it.

1. In the Anthropic Console make a workspace for the app and a key inside it. A key outside a workspace is
   refused with HTTP 400 unless `ANTHROPIC_WORKSPACE_ID` is set too, and the app cannot tell before its first call.
2. **Set a monthly spend limit for the workspace before the first deploy.** The app has its own limits, but
   this is the only one that survives a bug in this code.
3. Set `ANTHROPIC_API_KEY`.

The models and their effort are in `config.py`; `ANTHROPIC_STEP_MODELS` gives one step its own, for example
`{"figure": "claude-opus-5-6:high"}`. A model without a price in `models/pricing.py` is refused at start,
because the spend limits could not count it. The page reader starts only with a model and prompt that were
measured together. When a model declines a request, it goes once to the other one.

## Spend limits

Each call reserves the most it can cost before it is sent, and pays what it did cost afterwards. Reservations
count against every limit, so a limit cannot be passed by calls sent together. A call that does not fit waits
for others to finish, also those of other documents. If it cannot fit even then, because the money is spent,
the document's model work stops. The document then keeps every page, with the PDF's own text where the model
did not get to, and can be continued later.

A typed page costs about $0.057 on average, half of them under $0.035 and one in ten over $0.11 (125
pages of course files at list price), and the second look adds $0.013. At $0.07:

| Limit | Value | Pages | Why |
|---|---|---|---|
| Anthropic workspace, a month | yours | | The hard stop |
| `DAILY_SPEND_CAP_USD` | $10 | 140 | A busy day's money, at most $300 a month |
| `OPEN_TIER_DAILY_SPEND_CAP_USD` | $4 | 55 | All accounts made by open sign-up together, inside the $10, so strangers cannot use up what invited people need |
| `OPEN_TIER_USER_DAILY_SPEND_CAP_USD` | $1 | 12 | One such account |
| `MAX_USD_PER_JOB` | $6 | 85 | One document. Pages dense with maths and figures cost up to twice the average, so a long one can stop half way |
| `MAX_USD_PER_PAGE` | $1 | | A document may use at most this times its pages: a short document cannot run away |
| `IMAGE_PAGES_USD_PER_PAGE`, `IMAGE_PAGES_MAX_USD_PER_JOB` | $0.25, $7.50 | 55 | Instead of the two above for a document with scanned or handwritten pages, which cost about $0.13 each |
| `MAX_MODEL_CALLS_PER_JOB`, `MAX_MODEL_CALLS_PER_PAGE` | 1200, 80 | | Stop a loop. A 100-page document with every page read sends 100 to about 250 requests |
| `PER_USER_DAILY_PAGE_QUOTA` | 300 | | Three full documents a day for an invited person |
| `OPEN_TIER_DAILY_PAGE_QUOTA`, `OPEN_TIER_DAILY_REREADS` | 150, 30 | | A new account's pages and re-reads; its $1 stops it first |
| `MAX_NEW_ACCOUNTS_PER_DAY` | 100 | | Bounds a flood of sign-ups; the pool bounds the money |

`ops/limits.py` compares these with what a call can reserve. A limit under one call's reservation refuses the start;
softer problems are warnings in `ops launch-check`. Two of its warnings are true and accepted: the day's money does
not cover one person's 300 pages, and `MAX_USD_PER_JOB` does not cover a document of 100 dear pages (such a document
stops at the limit, keeps what was read, and can be continued). The figures there (`PLANNING_USD_PER_PAGE`,
`TYPICAL_PAGE_USD`) are also what the public pages' sentences about cost are built from: change them there only.

To measure a page's cost again: `readablestem ops step-report` for real documents, or, paying for the calls,
`uv run --env-file .env readablestem convert FILE.pdf --out out.html --max-usd 1.5 --fresh`.

### Concurrency

`MODEL_CONCURRENCY` (16) is how many calls of one document run at once; most of a conversion is waiting for
them. An answer of "too many requests" pauses every request of the process for the time it names. If
`model_call_retry` with status 429 is frequent in the logs, ask Anthropic for a higher rate or lower the
setting. All documents that convert together have at most twice as many out (32), however many they are.

## Sizing

### Memory, CPU and request size

**Memory.** Leave the service's limit unset: Railway bills what is used, and the plan's 8 GB is then the
limit. If you set one, 5 GB is the least, and below about 5.5 GB documents convert one at a time.

| What | Takes |
|---|---|
| The web process | 0.2 GB at the start, about 1.2 GB after large documents were opened; its caches are bounded |
| One conversion | 0.5 GB for up to 30 pages, 2 GB for a dense 100-page document; at most `CONVERSION_MEMORY_MB` and twice the file |
| 100 photographed pages | 2.4 GB with the web process, because each page is kept as a picture |
| Two documents at once, with uploads arriving | 3.6 GB at the most measured |
| 100 photographed pages with three short files beside them | No more than with one of 20 pages |
| Three uploads of 100 MB (`MAX_CONCURRENT_UPLOADS`) | About 900 MB, and their checks up to 0.5 GB each |
| Up to three more checks, with eight processors | 0.25 GB each while a typed file of 82 MB is cut, 1.2 GB each for a hostile one of 99 MB; only while 5.8 GB is free for the first, 6.6 for the second and 7.4 for the third |
| Two more of 100 MB that arrive in pieces (`web/pieces.py`) | 200 MB |

A second document starts only while 5 GB is free (`web/free_memory.py`), a third while 5.5 GB is and a fourth
while 6 GB is, and at most one of them has more than 20 pages. `free_mb` on the log lines `worker_started` and `job_claimed` is what was read. If it is far above the plan's memory, the container
does not show its limit and the check does not protect it: set `CONVERSIONS_AT_ONCE=1`. Do the same on a service short of memory. Hostile uploads can
together ask for more than is there; the kernel then ends a conversion first, which is run once more.

**CPU.** A page takes 2 to 3 seconds of processor time, mostly drawing pictures for the model. With fewer than four
processors a LaTeX file of more than 5 pages converts alone (docs/web.md, "Worker"). `processors` on the log line
`worker_started` is what was read.

**Time.** A document may take 180 seconds and 30 more for each page (`web/worker.py`), many times what it needs.

**Request size.** The app refuses a body over `MAX_LARGE_UPLOAD_MB` (100). Railway names no limit
of its own, but ends a request whose body is not whole after 5 minutes: 100 MB in one request needs about
2.7 Mbit/s. An upload over 4 MB therefore comes in pieces (`web/pieces.py`). One in a single request (without
JavaScript, or with no room for pieces) on a slower line fails with the browser's own error. After a first deploy, upload a PDF of about 95 MB; if Railway refuses it, lower
the setting.

**Database.** A process uses at most 10 connections. Storage: [operations.md](operations.md), "Storage".

### What is in the image

| Build argument (a variable on `web`) | Adds | Then |
|---|---|---|
| none | pandoc, for Word files and downloads (about 200 MB) | |
| `INSTALL_LIBREOFFICE=true` | LibreOffice Writer and Impress | The upload form takes Word and PowerPoint files, and the privacy page says so. `OFFICE_INPUT_ENABLED=false` turns it off again |
| `INSTALL_LATEXML=true` | LaTeXML, TeX Live's base, ImageMagick, bubblewrap (about 270 MB) | "LaTeXML" |

### LaTeXML

The build replaces ImageMagick's policy with `source/imagemagick-policy.xml`, which allows PNG, JPEG and GIF
only, and fails if that did not take. LaTeX uploads are accepted only when `FEATURE_LATEX_SOURCE` is true **and** the sandbox has passed its probe on
the running machine ([operations.md](operations.md), "Sandbox probe"). `FEATURE_WORD_SOURCE` needs the same sandbox.

Railway gives no user namespaces, so bubblewrap cannot start there and the sandbox is the Landlock one
([security.md](security.md), "Landlock backend"). CI cannot test it. To find out why the probe fails without
a deploy, run it in a container like Railway's:

```sh
docker build --build-arg INSTALL_LATEXML=true -t readablestem-probe .
docker run --rm --user 10001:10001 --read-only --tmpfs /tmp:rw,exec --cap-drop=ALL \
  -e READABLESTEM_SANDBOX_BACKEND=landlock \
  readablestem-probe readablestem ops sandbox-probe --require-latexml
```

It ends in `PASS` or `FAIL`; `landlock_step=` names the step that failed, and `can_<call>=` says whether the
container allows a system call the launcher needs. Podman takes the same options.

## Google sign-in client

1. In the Google Cloud console, open **Google Auth Platform**. Under **Branding** set the app's name and support
   email; under **Audience** choose **External** and publish it. While it is in Testing only the test users
   you list can sign in.
2. **Clients > Create client**, type **Web application**.
3. Add the redirect URI `https://YOUR_HOST/auth/callback`, exactly, and `http://localhost:8000/auth/callback`
   for local work.
4. Set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`.

Publishing does not let people in by itself: with `SIGNUP_MODE=allowlist` the app admits only those on its
list (`readablestem users allow ADDRESS`, or `/admin`).

## Microsoft sign-in on Railway

Optional. One registration serves every university; which of them may use it is `MS_ALLOWED_TENANTS`.

**1. Register the app** in the Microsoft Entra admin center (entra.microsoft.com), in a directory of your
own and not a university's.

- **App registrations > New registration.** Name `ReadableSTEM`; people see it when they sign in. Account types: **Multiple
  Entra ID tenants**, without personal accounts. Copy the **Application (client) ID**.
- **Authentication > Add Redirect URI > Web**: `https://readablestem.com/auth/microsoft/callback`, and
  `http://localhost:8000/auth/microsoft/callback` for local work. Leave both implicit-grant boxes unchecked.
- **API permissions**: keep `openid`, `profile` and `email`; remove `User.Read`.
- **Token configuration > Add optional claim > ID**: `email` and `xms_edov`. The second says whether the
  directory has verified the address's domain; the app ignores an address it marks as unverified.

**2. Make the client secret** (**Certificates & secrets**, 12 months). Copy the **Value**, not the Secret ID;
it is shown once. **Put the expiry date in your calendar: on that day Microsoft sign-in stops.** To rotate,
make a second secret, set it as in step 4, redeploy, then delete the old one.

**3. Choose the directories.** `MS_ALLOWED_TENANTS` takes directory ids, separated by commas; the app refuses to start on
anything else. Read a university's id from the `issuer` at
`https://login.microsoftonline.com/DOMAIN/v2.0/.well-known/openid-configuration`:

| Domain | Directory id |
|---|---|
| utdallas.edu | `8d281d1d-9c4d-4bf7-b16e-032d15de9f6c` |
| illinois.edu | `44467e6f-462c-4ea2-823f-7800de5434e3` |
| purdue.edu | `4130bd39-7c53-419c-b1e5-8758d6d63f21` |
| tamu.edu | `68f381e3-46da-47b9-ba57-6f322b8f0da1` |
| gatech.edu | `482198bb-ae7b-4b25-8b7a-6d7f32faa083` |

People from another directory see "Your organization is not set up for this beta" with its id. A listed
directory is not enough to get in: the person also needs an invitation, or `SIGNUP_MODE=open`.

**4. Set the variables.** The app refuses to start with only some of them, so set all three without
deploying, then deploy once.

```sh
railway variable set -s web MS_CLIENT_ID=<application-client-id> --skip-deploys
read -rs S && printf %s "$S" | railway variable set -s web MS_CLIENT_SECRET --stdin --skip-deploys
railway variable set -s web MS_ALLOWED_TENANTS=<id-1>,<id-2> --skip-deploys   # always the whole list
railway redeploy -s web
```

Type real values only in your terminal, never in a file here.

**5. Check.** Run the launch check (below), then sign in at `/login` with the Microsoft button.

**6. Admin consent.** Many universities let only their IT approve an app: the first person then sees "Need
admin approval". An administrator there opens this once, on one line, and lands on a short thank-you note:

```
https://login.microsoftonline.com/<directory-id>/v2.0/adminconsent?client_id=<application-client-id>&scope=openid%20profile%20email&redirect_uri=https%3A%2F%2Freadablestem.com%2Fauth%2Fmicrosoft%2Fcallback
```

Tell them that the app signs people in only, with no access to mail or files; who runs it; and where the
privacy notice and terms are. Some ask for publisher verification, which only the owner of the registration
can enrol for. Consent still has to be asked of each university.

## Backups

The `backup` service keeps the last 6 daily dumps, in the same Railway project as the database: losing the
project loses both. A copy elsewhere would be one more place where deleted documents live, so it would need
a short life and a sentence on the privacy page. Railway's own volume backups are off for the same reason. How
the daily run is checked and how to restore: [operations.md](operations.md), "Backups and restore".

## Ship a new version

Production is deployed from a checkout; no service is connected to GitHub.

1. If a public page changed, run `uv run python scripts/page_dates.py` and commit `web/page_dates.json`. No
   test checks it: forgetting it leaves an old "Last updated" on the site.
2. Run the launch check. Exit code 1 means something is unfinished: draft text, the demo, a setting or a limit. It
   prints names, never values.

   ```sh
   railway run -s web -- uv run readablestem ops launch-check
   ```

3. Set new variables ("Feature flags in production").
4. From a **clean checkout of `main`**, because uncommitted files are uploaded too:

   ```sh
   railway up --service web     # build, migrate, check /healthz, switch traffic
   railway up --service cron    # after a change to `ops`, and after every migration
   ```

   If the upload fails because the checkout is too large, export the commit
   (`git archive <commit> | tar -x -C <folder>`) and run
   `railway up <folder> --path-as-root --service web`.
5. Look at `/readyz`, at `/admin` for settings that differ, and at the log for `launch_blockers`.

For a new project, set the repository variable `LIVE_URL` to the site's address after the first `cron` and
`backup` runs; until both have reported, `/healthz/ops` answers 503. It turns on the checks of
[operations.md](operations.md), "Health and alerts".

## Roll back

In the `web` service's **Deployments** list, open the menu of the last good deployment and choose
**Rollback**. Railway keeps an image for 72 hours after it was replaced; later, deploy the old commit. Then fix on a branch and ship forward. If
data has to come back, restore a backup ([operations.md](operations.md), "Backups and restore").

Only the code goes back. Two things limit that.

**The database keeps its new schema.** Older code starts against it and logs `schema_ahead`, which works while
migrations only add. So **remove or rename something in two releases**: first ship code that no longer uses
it, later the migration.

**Documents converted by the newer release may not open.** Older code ignores a new field, and loses it when
it saves the result again. It refuses a value it does not know, such as a new kind of element (a new notice is accepted):
that document says "Converted by a newer version", keeps its page and download, and cannot be reviewed until
the newer release is back. After a raised `RENDER_VERSION` an idle worker remakes every document's file, from ten minutes after the start.
So roll back across such a release only before anything was converted, and otherwise fix forward.

| From | Back to the one before |
|---|---|
| 0.5.46 | At any time. The second look's count of further pages and the note about checks that did not run are lost when a result is saved, and a document stopped by the account's daily limit says "stopped for an unknown reason"; "Try again" works |
| 0.5.45 | At any time |
| 0.5.44 | At any time. Formulas in notes made since read as LaTeX |
| 0.5.43 | Only if you must. Marks and footnote links in table cells with maths are lost when a result is saved; convert such documents again |
| 0.5.42 | At any time. The day a person recorded their read-through is lost when a result is saved |
| 0.5.41 | Only before a document with a figure whose close-up was not needed |
| 0.5.40 | At any time, unless `FEATURE_SECOND_LOOK` has been on |
| 0.5.39 | Only before a document with a photograph the page reader described |

Further back than 0.5.39, fix forward: those releases expect tables that migrations have dropped, and refuse
most results stored since. [CHANGELOG.md](../CHANGELOG.md) says what each release stores.

**When you raise `PIPELINE_VERSION`, add a row.** Find out by running it: let the new code store a result with every new
value, then open that document with the previous release's code (its page, review, record and download), save one review change, and compare what is
kept.

## What it costs

Railway's plan is $5 a month with $5 of usage in it. The app, database and cron come to about $7 a month,
most of it the web process's memory. Set a usage limit in Railway's billing settings. The model is paid to
Anthropic and is bounded by "Spend limits".
