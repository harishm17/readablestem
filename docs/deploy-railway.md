# Deploying ReadableSTEM on Railway

This is the deploy guide. [deploy.md](deploy.md) explains the settings, spend limits, sizing and
sign-in clients in detail. Day-to-day running is in [operations.md](operations.md).

Railway documentation was read on 2026-10-14 (docs.railway.com: config as code, healthchecks,
pre-deploy command, cron jobs, Dockerfiles, backups, networking limits, pricing) and again on
2026-10-29 for the restart policy, deployment teardown (SIGTERM and draining) and log filters.
Anything that could not be confirmed from it is marked **confirm**.

```
Instructors ── https://readablestem.com ──> Railway edge ──> web service "web"
                                                              (Dockerfile; web app + 2 worker threads)
                                                                 │  private network
                                                                 ▼
                                                              Postgres service
Cron service "cron" (same repo and Dockerfile, hourly) ── `readablestem ops cron` ──> Postgres
Backup service "backup" (postgres:18 image, daily) ── pg_dump ──> Postgres, dumps on its volume
GitHub uptime.yml (a few times a day: GET /readyz, /healthz/ops and /demo) ──> readablestem.com
```

## As deployed

Production's settings are in `.railway/railway.ts`, next to the code:

- **Services.**

  | Service | Settings |
  |---|---|
  | `web` | Built from the repository Dockerfile (builder setting `RAILPACK`, see below); pre-deploy `readablestem db upgrade`; health check `/healthz` (300 s); restart policy not set in `railway.ts`, so Railway's default applies (on failure, 10 retries); one replica; domains readablestem.com and www.readablestem.com |
  | `cron` | Same image; start `readablestem ops cron`; schedule `7 * * * *`; restart policy `NEVER`; every variable a reference to `web` (`${{web.NAME}}`) |
  | `backup` | Image `postgres:18`; daily at 08:17 UTC `pg_dump` of the database (`PGURL=${{Postgres.DATABASE_URL}}`), written to a `.part` file on the private volume `/backups`, restored into a scratch database and compared with the live one (gzip reads back, completion line, every table, same `alembic_version`), and only then moved into place; on any failure it prints `backup_failed reason=...`, removes the file and exits 1; after a good run it records the `backup` heartbeat (`ops_heartbeat`); every run, a failed one too, deletes dumps older than 5 days except the newest good one, so the last 6 are kept; restart policy `NEVER`. The command is the bash script `backupScript` in `.railway/railway.ts` |

  A redeploy reuses the old deployment's settings; after changing a setting, deploy afresh with
  `railway up --service <name>`.
  The live builder setting reads `RAILPACK` (what `railway.ts` records, so the plan is empty), but
  the deployments of `web` and `cron` are built from the repository `Dockerfile`, which Railway
  picks up on its own. Keep the Dockerfile at the repository root.
- **Backups.** Railway's own scheduled backups need a Pro workspace, so the `backup` service
  above does the daily copy inside the same project. The privacy page's "kept for about 6 days"
  matches it. To restore: the six steps in docs/operations.md, "Restoring for real" (never into
  `$PGURL`, which is the live database). Every run also restores the new dump into a scratch database `restore_check`, checks it against
  the live database (every table, the same `alembic_version`), drops it and logs
  `backup_ok file=... tables=... alembic=...`; a dump that is cut short, does not restore or lacks a
  table fails the run and is not kept (`backup_failed reason=...`, docs/operations.md).
- **Google sign-in** is published (In production): any Google account can reach the sign-in.
  With `SIGNUP_MODE=allowlist` the app's own allowlist decides who gets in (`/admin`); with
  `SIGNUP_MODE=open` anyone with a verified Google account gets an account at the first
  sign-in, with the open-tier limits below.

## What is in the repository

| File | Used for |
|---|---|
| `.railway/railway.ts` | The whole Railway project as code: services `web`, `cron`, `backup`, the Postgres service, both volumes, domains, schedules, start and pre-deploy commands, health check. Every variable is listed by name with `preserve()`; values stay in Railway. |
| `.railway/package.json`, `.railway/package-lock.json` | Only the `railway` npm package (the TypeScript SDK that `railway.ts` imports). The app is Python; nothing else uses Node. |
| `tests/test_railway_config.py` | Fails if `railway.ts` stops naming the services, the health-check path stops being a route, the pre-deploy and start commands stop being real commands, a literal secret appears in it, or a `railway.json` comes back. |

### Changing the infrastructure

Run these from a checkout linked to the project (`railway link -p readablestem -e production`),
using the global `railway` CLI directly (not through `npx` or `timeout`: the CLI's version check
reads `$_` and breaks).

```sh
(cd .railway && npm install)   # once per checkout: installs the SDK
# edit .railway/railway.ts
railway config plan            # what would change in production; read it
railway config apply           # makes the change, after the same review
```

Rules that keep the plan honest:

- **An empty plan is the resting state.** "Your Railway configuration is already up to date"
  means the file and production agree. Run the plan after any change made in the dashboard; if it
  shows a difference, either put the change in the file or undo it in the dashboard.
- **Variables are managed.** A variable that exists in Railway but is missing from `railway.ts`
  appears in the plan as a deletion. After `railway variable set NEW=...`, add the name to
  `appVariables` (or `preserve()` it on the service) so the plan stays empty. A non-secret value may
  be written as a literal only if it equals what production has; secrets and anything changed from
  the dashboard stay `preserve()`.
- **Do not set `build.watchPatterns`.** With them `railway up` skips builds whose files did not
  match. Leave the `builder` the file records (`RAILPACK`) as it is: it is the live value, and the plan
  compares against it. The Dockerfile is what gets built regardless.
- **Applying never deploys code.** It changes service settings and creates or removes the
  resources the file names or drops. A settings change reaches a running service at its next
  deployment. Deploy code with `railway up`, below.
- To bring dashboard changes into the file instead, `railway config pull --variables managed --force`
  rewrites it from production (it drops the comments and the `preserved` helper; review the diff).

## Standing decisions

1. **Backups and the privacy page. Decided: daily only, kept 6 days; the privacy page says a
   deleted document can remain in a backup for up to about a week.** A deleted document stays
   in any dump taken before it was deleted. The `backup` service keeps the last 6 daily dumps (and
   the newest good one for as long as new ones fail, which the notice also says) and there are no weekly or monthly ones: more would stretch the promise, and the privacy page
   (`privacy.html`) would have to change first. Railway's own volume backups (daily kept 6 days,
   weekly 27, monthly 89) are not used; they need a Pro workspace.
2. **Off-site nightly dump to Cloudflare R2: not built.** See "Backups". The dumps live in the
   same Railway project as the database, so losing the project loses both. An R2 copy would add a
   second place deleted documents live, so it would need a short lifetime (an R2 lifecycle rule
   of 3 days) and a sentence on the privacy page.
3. **Cron: the Railway cron service.** It runs `readablestem ops cron`, which sends no model
   request.
4. **LibreOffice in the image (Word and PowerPoint uploads).** Off by default. To turn it on:
   variable `INSTALL_LIBREOFFICE=true` on the web service.
   Check `readablestem ops launch-check` first.
5. **Google sign-in client.** Published (In production), see "As deployed".

## Variables

Already set by hand on the web service: `ENV=prod`, `PORT=8080`, `BASE_URL=https://readablestem.com`,
`DATABASE_URL`, `MODEL_PROVIDER`, `ANTHROPIC_API_KEY`, `SESSION_SECRET`,
`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `CONTACT_EMAIL`, `ADMIN_EMAILS`,
`DAILY_SPEND_CAP_USD=10`, `PER_USER_DAILY_PAGE_QUOTA=300`, `TRUSTED_PROXY_HOPS=1`, the `FEATURE_*`
variables (their production values: "Feature flags in production" below). `SIGNUP_MODE` and the
open-tier variables in the next table are also set on web; the app starts without them, in
`allowlist` mode.

`PORT` must stay `8080`: the Dockerfile's start command is fixed to that port, and Railway
sends its health check to `$PORT`. `.railway/railway.ts` leaves the start command to the image.

Still to decide or set (none is required for the service to start; the app refuses to start in
production if a required one is missing, and logs the reason):

| Variable | Why | Suggested |
|---|---|---|
| `SIGNUP_MODE` | `allowlist` (the default) or `open`: whether anyone with a verified Google (or allowed Microsoft) account gets an account at the first sign-in (docs/web.md, "Sign-up modes and access tiers"). | **`open`** for the free beta anyone can try. Set it last, after the checks below. |
| `MS_CLIENT_ID`, `MS_CLIENT_SECRET`, `MS_ALLOWED_TENANTS` | Microsoft sign-in. All three or none. | Next section: "Microsoft sign-in on Railway". |
| `OPEN_TIER_DAILY_PAGE_QUOTA` | Pages a day for an account that signed itself up. Invited people keep `PER_USER_DAILY_PAGE_QUOTA` (300). | **`150`** (the default). The $1 a day a new account may spend pays for about 10 to 15 ordinary pages, so that stops it first. |
| `OPEN_TIER_DAILY_REREADS` | Model reads from the review screen (a marked equation, a table cell) a day for such an account. Each costs model spend that no page count bounds. | **`30`** (the default). |
| `STORAGE_PER_USER_MB`, `STORAGE_OPEN_TIER_MB`, `STORAGE_GLOBAL_MAX_MB` | Stored-bytes caps (docs/operations.md, "How much the uploads weigh"): per invited person, per open-tier person, and for the database as a whole. The database volume is 5000 MB and the nightly backup check restores a second copy on it, so the whole-service cap is 40% of it. | Leave unset: the defaults are **300**, **250** and **2000**. |
| `MAX_NEW_ACCOUNTS_PER_DAY` | Accounts open sign-up may make per UTC day, for the whole service. When it is used up, new sign-ins get "Sign-ups are full for today"; people with accounts are not affected. `0` pauses sign-up. | **`100`** (the default). |
| `OPEN_TIER_DAILY_SPEND_CAP_USD` | The part of `DAILY_SPEND_CAP_USD` that documents of such accounts may use together; invited people are not held back when it is spent. It is inside the daily cap, not added to it. | **`4`** (the default; $4 of the $10 day, so strangers can never take the instructors' whole budget). |
| `OPEN_TIER_USER_DAILY_SPEND_CAP_USD` | The part of that pool one such account may use a day. | Leave unset: the default is `1`. |
| `SOURCE_URL` | The footer's link to the source (AGPL). The default is the public repository, `https://github.com/harishm17/readablestem`, which has to exist before the first sign-in. | Leave unset, or set it to the deployed commit's URL. |
| `MAX_USD_PER_JOB`, `MAX_USD_PER_PAGE` | Per-conversion dollar caps. | Leave unset: the defaults for Claude are $6.00 and $1.00 (with every typed page read a page costs about $0.057 on average, so a 100-page document is about $5.70, and a dearer one stops part way with the text it has), and the start-up check refuses numbers that cannot work. A value set earlier (a job cap of $3.00 or $4.70) is too low for 100-page documents: unset it. |
| `FEEDBACK_URL` | The footer's Feedback link. | Leave unset: it becomes an email to `CONTACT_EMAIL`. A form service is a new data processor to name on the privacy page. |
| `RETENTION_HOURS`, `OPT_IN_RETENTION_DAYS` | Defaults 24 hours after the last activity, and 30 days for a document whose owner also lets the developer look at the results; "Keep for 7 days" is a per-upload choice with a fixed length (`web/retention.py`). Production uses the defaults; both are named in `railway.ts`, so a value set later is kept. | Leave unset. If you set them, the cron service needs the same values (reference the web service's). |
| `INSTALL_LIBREOFFICE` | Build argument, see decision 4. | Unset. |
| `FEATURE_LATEX_SOURCE` | Takes `.tex` files and zips of a LaTeX project (docs/web.md, "LaTeX source"; ADR 0008). Declared on `web` in `railway.ts`. | Production's value is in the production profile (it was turned on 2026-11-04 13:53 UTC, once the start-up sandbox probe passed on Railway, see "LaTeXML" below). Turn it on only after the image has LaTeXML (`INSTALL_LATEXML`) and `railway ssh -s web -- readablestem ops sandbox-probe --require-latexml` prints PASS. |
| `FEATURE_WORD_SOURCE` | Reads a `.docx` from the file itself (pandoc in the sandbox, `source/docx_reader.py`) instead of from a LibreOffice PDF; needs pandoc, a passing sandbox probe, and takes only files the reader's gate accepts, the rest go the PDF route (docs/web.md, "Word files read from the file"). Declared on `web` in `railway.ts`. | Production's value is in the production profile; off until real Word files have been read both ways. |
| `FEATURE_COURSE_GRANTS` | Course grants: an owner gives a person every document of a course (docs/web.md, "Course grants"). Declared on `web` in `railway.ts`. | Off, and stays off until the list in "Before `FEATURE_COURSE_GRANTS` is turned on" below is done. |
| `INSTALL_LATEXML` | Build argument: adds LaTeXML, TeX Live's base and ImageMagick (about 270 MB; see "LaTeXML" below). Needed for LaTeX source uploads, which also need the sandbox to pass `readablestem ops sandbox-probe` on this image. Declared on `web` in `.railway/railway.ts` so that `railway config apply` keeps it. | Leave as it is: the probe passes on Railway with it. |
| `RAILWAY_DEPLOYMENT_DRAINING_SECONDS` | How long Railway waits between SIGTERM and SIGKILL for the old deployment (its documented default is 0). The worker stops claiming at once on SIGTERM and gives its running job back; uvicorn waits up to 25 s for open connections, then the worker stop up to 3 s. | `35`, set as `deploy.drainingSeconds` on `web` in `.railway/railway.ts` |

The Google client needs `https://readablestem.com/auth/callback` as an authorized redirect URI
(exact match; the app sends `BASE_URL + /auth/callback`). Sessions are per host: sign in again at
the domain.

`TRUSTED_PROXY_HOPS=1` is right when the only thing in front of the app is Railway's edge. If the
domain's DNS goes through Cloudflare's proxy ("orange cloud"), there are two proxies and the value
is 2; with the wrong value the rate limits are shared by everyone or can be dodged with a forged
`X-Forwarded-For`. After the first deploy, check that two people on different networks hit separate
limits, or that the log's limiter key is not Railway's address (**confirm**: Railway's edge adds the
client address to `X-Forwarded-For`). After a deploy, search the logs for `proxy_hops_unexpected`:
it is logged once per process when `X-Forwarded-For` has more than `TRUSTED_PROXY_HOPS + 1`
entries, which means a proxy is missing from the setting (or a client forged the header). It
carries counts, no addresses. `readablestem ops launch-check` cannot see the live header; it
only flags `TRUSTED_PROXY_HOPS=0`.

Every request line in the log also carries `forwarded_parts`, the number of entries the
`X-Forwarded-For` header held when it reached the app (a count, never an address; 0 with no
header). To settle how Railway treats the header, send one public GET to a page that is not a
health route (those log at debug level) with a made-up two-entry header and read the count on its
line: 3 means Railway appends the address it saw, so the limiter keys on the real address
(`TRUSTED_PROXY_HOPS=1` is right); 1 means it replaces the header; 2 means it passes the header
through, and `TRUSTED_PROXY_HOPS` must change before anything else. **Not yet read in production**:
write the date and the count here when it is.

To rotate `SESSION_SECRET` without signing people out, use `SESSION_SECRET_PREVIOUS`
([security.md](security.md), "Rotating the session secret").

## Feature flags in production

The production value of every behavior setting (the feature flags, the equation checks, the
models and their effort, the thresholds) is in the production profile,
`src/readablestem/ops/production.profile.toml`, with the place each value was taken from. This page
does not repeat them; `railway.ts` names every one of them on `web` with `preserve()`, and the
defaults are in `src/readablestem/config.py`. Settings that are not about behavior (secrets,
addresses, accounts, spend and size limits) are only named in the profile, in its `operations` list;
`railway.ts` names them too, so that a value set in the dashboard survives the next apply.

The first profile was written from what the repository states, not from the dashboard, so it says
`confirmed = false`. While it does, a deploy whose settings differ from it starts, logs
`profile_mismatch` once per differing setting (the name, never the value) and lists the names on
/admin. To confirm it, read the variables (`railway variable list -s web`), correct the file's
values and their `source` lines, and set `confirmed = true`; from then on a difference refuses the
start. `readablestem ops profile-check` prints the same comparison for the environment it runs in
(`railway ssh -s web -- readablestem ops profile-check`). To change a setting in production, change
the profile and the variable in Railway in the same change. A release that changes a profile row
sets the variable first (`railway variable set -s web --skip-deploys NAME=value`, so the code
that is running is not deployed again under the new value), then deploys, then runs that check: the release is live when the
setting's name is not among the names that differ. `railway ssh` needs an SSH key registered
with the Railway account; where there is none, the start log of the new deployment says the
same (`railway logs -s web -d -n 200`: no `profile_mismatch` line before `app_started`; the
0.5.18 release was checked this way). The code defaults are not the profile's
values, so a deploy with a variable missing starts normally, stamps its results with the new
`PIPELINE_VERSION` and reads them the old way; only this check (and the names on /admin) shows
it. `/admin/health` and `/admin` show the profile's hash to an admin (the public `/healthz/ops`
gives the status word only); the image build writes the image facts
(`readablestem ops image-facts --write`, Dockerfile), which changes that hash with what the
image carries.

A row of the profile that switches a behavior or picks a model may carry `reason` (one sentence,
why production has that value) and `eval` (the repository path of the report that measured it,
or `none`); "not stated" means the repository gives no reason. /admin shows both next to each
setting that differs. They are not in the hash, and the file's header says one person owns every
switch.

Limits in production (each equals the code default in `config.py`, except the per-user page quota and the daily
spend cap, which are set on `web`): 100 pages and 50 MB per upload (`MAX_PAGES_PER_JOB`, `MAX_UPLOAD_MB`); a file of up
to 500 pages and 100 MB is kept for choosing pages (`MAX_SOURCE_PAGES`, `MAX_LARGE_UPLOAD_MB`);
open tier 150 pages a day, of which its $1 pays for about 10 to 15; invited 300 pages a day (`PER_USER_DAILY_PAGE_QUOTA`); stored-upload caps
of 250 MB per open-tier person, 300 MB per invited person and a 2000 MB database
(`STORAGE_*_MB`; these cap what is stored at a time, not what is uploaded per day); a spend cap of
$6 per job and $10 a day for the site, of which open-tier accounts may use $4.

## Before `FEATURE_COURSE_GRANTS` is turned on

Course grants (WS27.1, docs/web.md "Course grants") let an owner give a person every document of a
course. They are off in code and in the production profile, and with the switch off the public
pages are accurate. Do not set it to `true` on `web`
until the sentences below are changed or made conditional; the code does not do that for them,
except the one in `privacy.html`, which already follows the switch (`course_grants_on`).

1. **These sentences are false or incomplete once it is on** (`src/readablestem/web/templates/`):
   - `security.html`, "Who can open a document": "Only the person who uploaded it, and the people they
     name": a course can be shared too, and the people reach documents added later.
   - `account.html` ("People you share a document with see it beside your address" and "Includes reads
     by people you share with"): both should also name a course's people.
   - `privacy.html`: the access sentence is already conditional on `course_grants_on`.
   - Unchanged and still true: `_retention_table.html` and `privacy.html` (a document
     is deleted on its schedule whoever can open it).
2. **Tell the owners what a grant is.** A grant covers documents added later; taking a document out
   of the course ends it; nothing is emailed; the grantee must sign in with Google or
   Microsoft with that exact address. The course page says this; the help pages do not yet.
3. **Know what it does not do.** No teams, departments or offices, no hand-over of a course, no
   usage totals. A grant is a person's address, not a role in an organization. The grantee's reads
   count against the owner's allowance.

## Microsoft sign-in on Railway

Microsoft sign-in ("Sign in with your university account") is built (`web/microsoft.py`) and stays off
until three variables exist on the **web** service. `.railway/railway.ts` already names them
(`MS_CLIENT_ID`, `MS_CLIENT_SECRET`, `MS_ALLOWED_TENANTS`, all `preserve()`), so `railway config apply`
keeps whatever you set. Naming a variable that has no value yet changes nothing in the plan. Cron does
not need them. The portal labels below are explained in deploy.md, "Microsoft sign-in app
(Entra ID)"; how the app checks the tokens is in web.md, "Sign-in, sessions and CSRF".

**1. Register the app** at entra.microsoft.com, in your own directory (a free one works), not a
university's.

- App registrations, **New registration**: name `ReadableSTEM`; supported account types **Multiple
  Entra ID tenants** (older wording: "Accounts in any organizational directory"); no personal
  accounts. Copy the **Application (client) ID**.
- Authentication, **Add Redirect URI**, platform **Web**: `https://readablestem.com/auth/microsoft/callback`
  (the app sends `BASE_URL` + `/auth/microsoft/callback`, and the match is exact), plus
  `http://localhost:8000/auth/microsoft/callback` for local work. Leave both implicit-grant boxes unchecked.
- API permissions: keep `openid`, `profile` and `email` and remove `User.Read`.
- Token configuration, **Add optional claim**, type **ID**: `email` and `xms_edov`.

**2. Create the client secret.** Certificates & secrets, **New client secret**, 12 months. Copy the
**Value** (not the Secret ID); Microsoft shows it once. Put the expiry date in your calendar a few weeks
ahead: on that day Microsoft sign-in stops working (Google keeps working). To rotate, create a second
secret, run the `MS_CLIENT_SECRET` command below with the new Value, redeploy, then delete the old secret.

**3. Allowed directories.** `MS_ALLOWED_TENANTS` lists the directory (tenant) ids that may sign in,
comma-separated, lower-case GUIDs (the app refuses to start on anything else, such as a domain name or
`common`). People from any other directory see "Your organization is not set up for this beta" with their
directory id. The ids read on 2026-11-03 (re-check one with
`https://login.microsoftonline.com/DOMAIN/v2.0/.well-known/openid-configuration`, the id in `issuer`):

| Domain | Directory id |
|---|---|
| utdallas.edu | `8d281d1d-9c4d-4bf7-b16e-032d15de9f6c` |
| illinois.edu | `44467e6f-462c-4ea2-823f-7800de5434e3` |
| purdue.edu | `4130bd39-7c53-419c-b1e5-8758d6d63f21` |
| tamu.edu | `68f381e3-46da-47b9-ba57-6f322b8f0da1` |
| gatech.edu | `482198bb-ae7b-4b25-8b7a-6d7f32faa083` |

Start with UTD only and add a university when its IT team has approved the app (step 6). Being in
the list is not enough to get in: the person's address must be on the allowlist
(`readablestem users allow EMAIL`), or `SIGNUP_MODE=open`.

**4. Set the variables** from a checkout linked to the project (`railway link -p readablestem -e
production`). The app refuses to start when a client id or a secret is set without the rest, so set all
three with `--skip-deploys` and deploy once, never in between. Without `--skip-deploys`, each
`railway variable set` starts a deployment at once. Apply this `railway.ts` first (plan, review, apply:
"Changing the infrastructure"), so the next apply does not delete the values.

```sh
railway variable set -s web MS_CLIENT_ID=<application-client-id> --skip-deploys
printf %s '<client-secret-value>' | railway variable set -s web MS_CLIENT_SECRET --stdin --skip-deploys
railway variable set -s web MS_ALLOWED_TENANTS=8d281d1d-9c4d-4bf7-b16e-032d15de9f6c --skip-deploys
# later, to add a university: the whole list again, comma-separated
railway variable set -s web MS_ALLOWED_TENANTS=<id-1>,<id-2> --skip-deploys
```

Type the real values only in your terminal. `printf` keeps the secret out of the process list; to
keep it out of the shell history too, run `read -rs S` first and use `printf %s "$S"`. Never put a real
value in a file of this repository.

**5. Deploy and check.** `railway redeploy -s web` (the same build with the new variables) or the next
`railway up --service web`. Then:

```sh
railway run -s web -- uv run readablestem ops launch-check
```

The launch check lists a half-set group (`settings: MS_...`); the app logs the same reason and does not
start. Open `https://readablestem.com/login`, choose the Microsoft button and sign in with your UTD account.

**6. Admin consent.** If Microsoft says "Need admin approval", a UTD IT administrator opens this once
(one line; use the directory id of that university and your client id):

```
https://login.microsoftonline.com/<directory-id>/v2.0/adminconsent?client_id=<application-client-id>&scope=openid%20profile%20email&redirect_uri=https%3A%2F%2Freadablestem.com%2Fauth%2Fmicrosoft%2Fcallback
```

Publisher verification (Branding & properties) is only needed if an IT team asks for it.

## Rules for the web service

- **One replica.** Rate limits and the upload gate are per process. Two documents already convert at
  once in it (docs/web.md, "Worker").
- **`DATABASE_URL`** uses the `postgresql+psycopg://` scheme and Railway's private hostname, as a
  reference to the Postgres service (for example
  `postgresql+psycopg://${{Postgres.PGUSER}}:${{Postgres.PGPASSWORD}}@${{Postgres.RAILWAY_PRIVATE_DOMAIN}}:${{Postgres.PGPORT}}/${{Postgres.PGDATABASE}}`).
  Production refuses SQLite, a non-https `BASE_URL`, and any missing key.
- **Migrations run before each deploy,** through `preDeployCommand`: `readablestem db upgrade`
  (`alembic upgrade head`) in a separate container on the private network with the service's
  variables. The app does not migrate itself: in production it refuses to start against a schema that
  is missing or behind its code (`require_migrated`), and it accepts one that is ahead, so a failed
  pre-deploy command stops the deploy and the old version keeps serving. Write migrations additively
  (deploy.md, "Roll back").
- **The health check reads `/healthz`, not `/readyz`.** Railway uses it only to decide whether a new
  deployment may take traffic. `/healthz` needs the database and nothing else. `/readyz` also needs
  the worker thread and the model provider to be set up, so a provider problem would block a deploy
  that is otherwise fine and a worker starting late would be read as a failed deploy. `/readyz` is
  what the GitHub uptime check (a few times a day) and your own monitoring should read. `/healthz/ops`
  says the backup and the cron ran lately, as a status word only (below); the admin page and
  `/admin/health` say which one is late. Railway's health check sends its requests from the host name
  `healthcheck.railway.app`; the app does not restrict host names, so nothing needs adding.
- **Admins.** `ADMIN_EMAILS` makes admins at startup; `railway ssh -s web -- readablestem users list`
  shows them. `readablestem users allow EMAIL` invites an instructor; allowing someone who signed up
  with `SIGNUP_MODE=open` gives them the invited limits.
- **Uptime checks.** The repository variable `LIVE_URL=https://readablestem.com` turns on
  `uptime.yml`: `/readyz`, `/healthz/ops` and `/demo` a few times a day. On a new project
  set it after the first `cron` and `backup` runs (`/healthz/ops` is 503 until both have reported).
  Who gets the failure emails, and when GitHub turns the schedule off: docs/operations.md, "Health,
  readiness and shutdown".

## Cron

The hourly task aggregates finished jobs into content-free counts, then deletes everything past
its retention time (aggregation first, so the counts survive; the purge runs even if aggregation
fails). The web app's worker thread also runs the purge hourly as a backstop, so a stopped cron
never breaks the 24-hour deletion promise; it only stops the counts and logs
`purge_backstop_deleted`.

The service runs `readablestem ops cron` (exit 1 if aggregation failed, after the purge ran), which
needs only the database.

1. The `cron` service is declared in `.railway/railway.ts` (same repository and Dockerfile as the
   web service); `railway config apply` creates it from the file.
2. The file gives it start command `readablestem ops cron`, cron schedule `7 * * * *`, no
   pre-deploy command, no healthcheck, restart policy Never. Keep it that way: a pre-deploy
   command here would run the migration too, and two services migrating at once can race.
3. Variables on the cron service (minimum):

   | Variable | Value |
   |---|---|
   | `DATABASE_URL` | `${{web.DATABASE_URL}}` (use the web service's real name) |
   | `ENV` | `prod` |
   | `RETENTION_HOURS`, `OPT_IN_RETENTION_DAYS` | `${{web.RETENTION_HOURS}}` etc. only if set on web |

   The CLI reads settings without the production start checks, so the model keys, session secret and
   OAuth settings are not needed here.
4. Schedule `7 * * * *` (UTC, every hour at minute 7). Railway allows at least 5 minutes between runs and skips
   a run if the previous one is still active; the task takes seconds and exits.
5. Check: after the first run, the cron service's logs show a line like
   `aggregated_jobs=0 jobs_deleted=0 blobs_deleted=0 unaggregated_deleted=0`. To run it once by hand,
   open the cron service's latest deployment and redeploy it (**confirm** the dashboard offers it); the
   private database hostname does not resolve from your own machine, so `railway run` cannot do it.
6. The cron service's failed runs show
   in its deployments list; `purge_backstop_deleted` in the web logs means the cron is late.

The cron service runs the same image as the web service and is billed only for the seconds it runs.
Its build is not charged.

## Backups

The Postgres service stores its data on a Railway volume. The `backup` service in
`.railway/railway.ts` is the backup: daily at 08:17 UTC it dumps the database with `pg_dump`
to `/backups/readablestem-<date>.sql.gz` on its own volume (`backup-volume`), restores the dump
into a scratch database, checks it against the live database and logs
`backup_ok file=... tables=... alembic=...` (or `backup_failed reason=...` and a failed run), and
records the heartbeat that `/healthz/ops` reads. It keeps the last 6 dumps, and always the newest good one. The privacy page's "about 6 days" matches that (decision 1). Railway's own
volume backups (docs.railway.com/volumes/backups) are not switched on.

Restore with the six steps in docs/operations.md, "Restoring for real" (drill: not yet done):
stop `web` and `cron`, `CREATE DATABASE restored`, `gunzip -c … | psql` into that database,
`readablestem ops replay-erasures`, `readablestem ops backup-check`, then point `DATABASE_URL` (and
the backup's `PGURL`) at it and scale back up. Inside the `backup` service `$PGURL` is the live
database: piping a dump into it restores over production.

Check that it runs: `/healthz/ops` (and the GitHub uptime job that calls it), or the `backup`
service's latest deployment log, which should show today's `backup_ok` line. A run that fails
shows in the deployments list and as `backup_failed reason=...`.

Prove a restore before real users. With a scratch database: `readablestem ops restore-drill`
(pg_dump into a scratch database and back, counts only) and `readablestem ops backup-check` on a
restored copy (schema at head, tables present, an admin). Both need the Postgres client tools and a
database URL reachable from where you run them; use Railway's public TCP proxy URL for a one-off,
then remove the proxy.

## Memory, CPU and request size

**Memory.** Each conversion runs in a child process of the web service (docs/web.md, "The conversion
runs in a child process"), and what the document holds sets the child's peak, not its page count: about
0.5 GB for 6 to 30 pages, about 2 GB for a dense 100-page document (hundreds of equations, dozens of
figures and tables). The web process starts near 0.2 GB beside it and grows with what people open: about
0.5 GB after five people review a 100-page document with a thousand open decisions, and about 1.2 GB after
pages of 7 and 29 MB are opened. What it keeps for the next request is bounded: 64 MB of figure
images, 32 MB of page pictures, 64 MB of drafts and of finished files being compared, 16 MB of their equations,
128 MB of student pages cut into words and pictures,
16 MB of listening transcripts, 1 MB of the symbols that documents of a course use, and 256 KB of the page
numbers where chapters of waiting large files start. The image sets `MALLOC_ARENA_MAX=2`: glibc otherwise adds a memory arena
for nearly every new thread, and the process keeps them. After 5,200 small requests with two bursts it held
about 215 MiB with the setting and 295 MiB without (2026-12-26, a 16-core machine, five runs each); for
large documents the saving is small beside what the pages themselves take. LibreOffice adds nothing to the
peak: it has ended before the child reaches it (measured
with Word files; PowerPoint is not measured). An upload is held once while it is read and twice more by
the database driver when it is stored, so one of 100 MB adds about 300 MB, and
`MAX_CONCURRENT_UPLOADS=3` of them 900 MB, with 25 MB more for small ones that arrive meanwhile. The probe that checks an upload before layout has its own
address-space cap of 768 MB, and 8 times the file more until it loads a page. It uses less (50 to
220 MB measured for ordinary files, the most for one of 95 MB, and 483 MB for the heaviest altered test file). At most three run at once in the
process (`MAX_CONCURRENT_UPLOADS`), files checked before their turn included; the checked bytes of those
(at most 100 MB each) wait in the web process. One child more waits for the next file all the time
(`web/probe_child.py`): about 70 MB resident, 34 MB of it its own. If hostile files filled every cap, that is 4.7 GB of address space.

A document of photographed pages is the other large case,
because each page is kept as a picture of 4 to 8 MB: for 100 pages with 383 MB of pictures the web process
and its child together peaked at 2.2 GB, while the finished page was made (2026-12-27, every page kept as a picture), and
each further MB of pictures adds 4.4 MB. So the web process takes at most 400 MB of one conversion's answer
(`isolated_convert.MAX_KEPT_BYTES`), which is 2.3 GB at the peak.

Two documents convert at once, at most one of them over 20 pages (docs/web.md, "Worker"), so the second adds
a short one. Measured 2026-12-27 in a scope limited to 8 GB with no swap: those 100 photographed pages alone
peaked at 2.4 GB; beside 20-page photographed files (77 MB of pictures each), with both finished pages made at
the same moment and files of 81 MB uploaded meanwhile, at 3.6 GB.

The second starts only while **5 GB** is free (`web.free_memory`): the two at that peak, and every place for
uploads taken by the largest and heaviest files measured (2.4 GB). Free is what is left under the container's
limit, or on the machine when the container has none; cached files do not count as used. With less, or when
the numbers cannot be read, the second waits its turn and is looked at again at every poll; the first never
waits. With 8 GB that leaves 3 GB for what is in use when the second starts. `free_mb` in the log lines
`worker_started` and `job_claimed` is what was read. A number far above the plan's 8 GB there means the
container does not show its limit (cgroup v1, or `/sys/fs/cgroup` not mounted), so this check does not hold:
set `CONVERSIONS_AT_ONCE=1`, or accept what the next paragraphs say.

**One at a time again.** `CONVERSIONS_AT_ONCE=1` on `web` (Railway restarts the service, with the same
version). It is for a service short of memory, and for a model so fast that pages get slow while two convert.
Waiting out a model service that asks for a slower pace stays as it is: that does not depend on it.

`.railway/railway.ts` sets no memory limit for `web` (nor CPU). Leave it unset: Railway bills memory by
use, not by what is allowed. The service then has the plan's 8 GB (`railway metrics --memory`, 2026-12-27;
the most used in the week before was 0.64 GB), which holds the two documents at their peak (3.6 GB, uploads in it) and 0.9 GB for what else the web
process does. It does not hold hostile uploads that fill every cap (4.7 GB) at that same moment, if they come
after the second document started: with one document it just did. The kernel then ends the process it picks,
first of all a conversion, which is run once more. That is the sum
for honest conversions: one whose process a hostile file took over may use all of its own cap (3 GB and twice
the file). If you set a limit (Settings > Resource limits, **confirm**), **5 GB** is the least,
and below about 5.5 GB documents convert one at a time.

**CPU.** One vCPU is enough for one document, and two at once share it (deploy.md: about 20 CPU-seconds for a 30-page document, about 25 for 100 pages and 35 for 100 pages with 51 MB of pictures, measured 2026-11-03 on one CPU with fake models: 31 s and 44 s of wall time). The service may use the plan's 8 vCPU (`railway metrics --cpu`, 2026-12-27), so timings taken on one CPU are the worst case. Replicas: 1.

**Request size.** `MAX_LARGE_UPLOAD_MB=100` (and `MAX_UPLOAD_MB=50`) apply. The app enforces its own limits: it refuses a request whose declared length or
streamed size is over `MAX_LARGE_UPLOAD_MB` (middleware in `web/security.py`, `web/uploads.py`) and
the form tells the person. Railway's documentation (networking specs and limits) states no maximum
request body size; it states that a request body must finish uploading within 5 minutes, a request
may run up to 15 minutes while data moves (5 minutes idle), headers are limited to 32 KB, and there
are 10,000 concurrent connections. So the app's 100 MB cap should be the effective one, but that is an absence of a documented limit and not a
guarantee: **confirm after the first deploy by uploading a PDF of about 95 MB at the domain**, and if Railway
refuses it, lower `MAX_LARGE_UPLOAD_MB`. The 5-minute upload window matters for slow
connections: 100 MB in 5 minutes needs about 2.7 Mbit/s (30 MB needed 0.8). A slower upload fails with the browser's own error. Railway's
proxy passes a body on as it arrives (2026-12-27: the app answered a request, over HTTP/1.1 and HTTP/2, with 4 kB of its 2 MB sent), so a
slow upload occupies the app all that time (docs/web.md, "Uploads and limits").

**LibreOffice.** The Dockerfile declares `ARG INSTALL_LIBREOFFICE=false` in its final stage, and
Railway makes a service's variables available to Dockerfile builds, which a Dockerfile must pick up
with `ARG`. So setting the service variable `INSTALL_LIBREOFFICE=true` and redeploying installs
LibreOffice Writer and Impress. Check the build log for the `apt-get install` step, and that the
upload form then offers Word and PowerPoint. Unset it to go back.

**LaTeXML.** The Dockerfile declares `ARG INSTALL_LATEXML=false` in its final stage. Setting the
service variable `INSTALL_LATEXML=true` (declared in `railway.ts`, so an apply keeps it) and
redeploying installs the distribution's `latexml` package (0.8.8) with `--no-install-recommends`; it
depends on TeX Live's base (`texlive-latex-base`), ImageMagick and their Perl bindings. The same step installs `bubblewrap` (the sandbox LaTeX source runs in) and `util-linux` (`prlimit`), and the build fails if `bwrap` or `prlimit` is missing, so `readablestem ops sandbox-probe` on Railway tests the sandbox of this image. Right after
the install the build replaces ImageMagick's `policy.xml` with `src/readablestem/source/imagemagick-policy.xml`:
nothing is allowed except PNG, JPEG and GIF, and PS, EPS, PDF, XPS, URL, HTTP(S), FTP, MVG, MSL, TEXT,
LABEL, SVG and `@file` paths are named as denied. The build fails if no policy file was replaced or
`identify -list policy` does not show the PDF denial. **Size:** measured with `podman build` of the
same `apt-get` steps on the pinned `python:3.12-slim-trixie` (pandoc already in it): 324.3 MB before,
594.4 MB after (+270.1 MB, one layer of 270 MB; the plan's estimate of 0.6 GB was too high for this
base). The first Railway build prints the real image size; write it here. Check the build log for the
two `LaTeXML version 0.8.8` lines and the `1` printed by the policy check. Nothing in the app uses
LaTeXML until the LaTeX-source switch (`FEATURE_LATEX_SOURCE`) is on, and that switch stays off
until `readablestem ops sandbox-probe --require-latexml` prints PASS on the deployed image
(docs/operations.md, "Sandbox probe"); the web process also runs that probe at start-up, shows it
on `/admin/health` under `sandbox` (admin only), and keeps the source features switched off in effect unless it
passed, so a flag set by mistake does nothing under a FAIL.

**The sandbox on Railway.** The start-up sandbox probe passes with the Landlock backend, and
`FEATURE_LATEX_SOURCE` was turned on in production on 2026-11-04 (its value now: the production profile,
"Feature flags in production" above).

- **Bubblewrap cannot start on Railway.** The platform gives no unprivileged user namespaces (the
  probe reports `bwrap=ok` but `sandbox_start=fail`), and the container already runs under seccomp
  mode 2 as uid 10001 (`seccomp_mode=2`, `user=uid-10001`). So the sandbox is the Landlock backend
  (`core/landlock_exec.py`; docs/security.md, "Landlock backend"); the container's own filter allows
  every call the launcher needs (the probe's `can_...` lines).
- **Orphans and pid 1.** With the web app as pid 1 of the container, nothing reaps what the
  sandbox leaves when its caller is killed (a deadline kill of the conversion child, a crash): the
  program's orphans and the launcher itself are re-parented to pid 1 and stay as zombies, and a
  hostile document can cause that on purpose. The image therefore has `tini` as its ENTRYPOINT
  (`ENTRYPOINT ["tini", "--"]`, then the unchanged CMD), so tini is pid 1 and reaps every orphan.
  `web` has no `start` command in `railway.ts` (a start command replaces the image's CMD, and
  whether Railway keeps the ENTRYPOINT behind a custom start command is not something this
  repository has verified): it runs the image's CMD behind the ENTRYPOINT. `cron` and `backup` do
  have start commands; they run no sandbox. After a deploy, `init_process=tini` in the probe on
  `/admin/health` (`sandbox.checks`, admin only) shows the ENTRYPOINT is in force; any other name means the
  app is pid 1 again. In the container reproduction below, the cleanup probe leaves one zombie
  with the app as pid 1 and none with an init (`podman run --init`).
- **The task limit is the kernel's count, not `/proc`'s.** The kernel counts every task of uid 10001 in
  the user namespace, including ones this container's `/proc` does not show, so the launcher asks the
  kernel (`landlock_exec.fork_fits`, `count_tasks`) before it sets `RLIMIT_NPROC`. A limit below the
  real count makes every fork fail.
- **When LaTeX source is switched on.** `FEATURE_LATEX_SOURCE` takes effect only while the web
  process's start-up probe reports PASS (`/admin/health`, `sandbox.result`); it was switched on after
  a deploy showed PASS there (2026-11-04), and a later FAIL switches it off in effect.

CI builds the image with the argument once and checks the
versions and the policy (job `docker build (no push)`); the sandbox itself cannot be probed inside CI's
Docker, which does not allow user namespaces.

**Reproducing the probe in a container like Railway's** (no shell on Railway; this is how a
failing probe is found without a deploy). Build the image with LaTeXML, then run the probe as the
service's user, with a read-only root, the runtime's default seccomp profile, `/proc` as the runtime
mounts it, and no extra privileges (the app's code is the process that starts the sandbox, and it
may be pid 1 there, as in a container):

```
docker build --build-arg INSTALL_LATEXML=true -t readablestem-probe .
docker run --rm --user 10001:10001 --read-only --tmpfs /tmp:rw,exec --cap-drop=ALL \
  readablestem-probe readablestem ops sandbox-probe --require-latexml
```

With podman the same flags work (`podman run`; add `--init` to put an init in front, as the
image's ENTRYPOINT does, and compare the zombies `ps -eo stat,pid,ppid,cmd` shows after the
sandbox's caller is killed). On a host where unprivileged user namespaces are
allowed, bubblewrap will start and the Landlock backend is not tried; to see the Landlock path
there, add `-e READABLESTEM_SANDBOX_BACKEND=landlock`. The output ends in `PASS` or `FAIL`; when the
Landlock backend does not start, `landlock_step=` names the setup step that failed
(docs/security.md, "Why it did not start") and `can_<call>=` says whether the container's seccomp
profile allows each call the launcher needs.

**pandoc.** The Dockerfile installs pandoc from the distribution in every build (no build argument):
it makes the Word download (docs/output.md, "The Word export"). It adds about 200 MB to the image (the
installed size of the Ubuntu pandoc 3.7 package is 201,810 kB; the Debian trixie package should be of the
same order, so **read the real before and after sizes from the first Railway build**). One run on the
7-picture demo page (700 KB of HTML) took 0.7 s and 248 MB resident, measured on the development box with
pandoc 3.7; the web service lets two run at once and caps each at 2 GB of heap, so allow for about 0.5 GB
more while two Word files are made. Check the build log for the pandoc version line.

## Ship a new version

Production is deployed from a checkout; none of its services is connected to GitHub (`source` is empty
in `railway.ts`, so `railway config apply` does not change that).

- **First, the pages' dates.** If a public page changed since the last release, run
  `uv run python scripts/page_dates.py` and commit `web/page_dates.json`. No test checks it: a date
  that is not written is an old "Last updated" on the site.
- **From a clean `main` checkout:** `railway up --service web` uploads the working tree
  (`.dockerignore` applies), builds the Dockerfile, runs the pre-deploy migration, checks `/healthz`,
  then switches traffic. It deploys uncommitted files too, so run it from a clean tree. Deploy the
  cron service the same way (`railway up --service cron`) after changes that touch `ops`, and with
  every release that has a migration, right after the web service: the cron job's older code would
  still ask for what the migration removed.
  `.railwayignore` keeps `.claude/` and `.git/` out of the upload: a checkout that holds coding
  agents' worktrees is many gigabytes with them, and its upload failed in November 2026. If an
  upload from the checkout fails all the same, export the commit to an empty folder
  (`git archive <commit> | tar -x -C <folder>`) and name the folder: `railway up <folder>
  --service web`, run from the linked checkout.
- **GitHub-connected deploys** (not used today) would be a `source: github(...)` on the service in
  `railway.ts`, applied with the plan and apply steps above. Do not give it `build.watchPatterns`
  unless every deploy comes from GitHub: with them `railway up` skips builds.

Infrastructure changes and code deploys are separate: `railway config apply` changes settings,
`railway up` ships code. Nothing in this repository runs either for you, and none of the checks in
this guide need them.

**Roll back.** In the web service's **Deployments** list, open the menu of the last good deployment
and choose **Rollback** (Railway keeps images for 72 hours after removal; **confirm** the menu name).
This switches the code only. The database is not rolled back and the pre-deploy migration does not run
backwards: an older version starts against a newer schema (it logs `schema_ahead` and carries on), which
works while migrations are additive. A release whose migration removed or renamed something needs a
forward fix or a backup restore (deploy.md "Roll back" explains this and the stored-results limit).
A newer release can store a value the older code refuses to load: a rollback across such a release
is safe only until the first document is converted, or its file made again (which an idle worker does for every
document from ten minutes after the start when `RENDER_VERSION` was raised), by the new release, and after that the older code
answers 500 for each such document, so fix forward.
Then fix on a branch and ship forward.

## Logs and monitoring

- Dashboard: service > **Logs** (Deploy logs for the running service, Build logs, and Pre-deploy logs
  for the migration).
- CLI (read-only): `railway logs --service web` (add `--build` for the build log; `railway logs --help`
  for the flags in your version), `railway status`.
- Logs are JSON, one event per line, with no document content. Useful messages:
  `purge_done`, `purge_backstop_deleted` (the cron is late), `rate_limited`, `launch_blockers` (count at start),
  `sigterm_received`, `schema_ahead`.
- Railway keeps logs for a limited time (**confirm** for Hobby), so they are not a record of anything.
- Alerts: use Railway's project
  notifications (Settings > Notifications, for failed deploys and crashes; **confirm**), the GitHub
  uptime workflow (a few times a day: `/readyz`, and `/healthz/ops`, which goes 503 when the daily backup or the
  hourly cron did not finish), and the model provider's own spend alert (the hard stops are the provider's workspace limit
  and `DAILY_SPEND_CAP_USD`).

## Running the launch check against production

`readablestem ops launch-check` needs no database. It reads the settings from the environment and the public
templates from the checkout, and prints what is unfinished (draft pages, the demo, production settings, spend
limits). Run it from a checkout of the deployed commit, with the web service's variables:

```sh
railway link            # once: pick the project, the production environment and the web service
railway run -s web -- uv run readablestem ops launch-check
```

`railway run` runs the command on your machine with the service's variables in its environment; nothing is
changed on Railway, and the command prints item names only, never a setting's value. Do not use a command that
echoes the environment. Alternatively `railway ssh -s web -- readablestem ops launch-check` runs it in the
container, with the same result. Exit code 1 means items remain; `launch_blockers=0` is the goal.
Before the Google client is published, the launch-check items are what clear it.

## What it costs

Railway Hobby is $5 a month and includes $5 of usage. Usage is billed per use: memory $10 per GB-month,
CPU $20 per vCPU-month, volume storage $0.15 per GB-month, network egress $0.05 per GB; builds are free.
Rough estimate, to be replaced by the Usage page after the first week:

| Item | Assumption | About per month |
|---|---|---|
| Web service memory | 0.4 GB resident all month | $4 |
| Web service CPU | idle polling plus a few conversions, about 0.05 vCPU on average | $1 |
| Postgres service (memory, CPU, volume) | small database, about 0.15 GB resident | $2 |
| Cron service | seconds an hour | under $0.20 |
| Egress | pages and downloads | under $0.50 |
| **Usage** | | **about $7** |

The bill is the $5 subscription plus any usage above the $5 included: about $7 on these numbers.

So expect $5 to $8 a month for the app and database, not counting the model: Claude is paid separately and is
capped at `DAILY_SPEND_CAP_USD=10` a day by the app (at most about $300 in a 30-day month if the cap were hit
every day; measured costs are about $0.004 to $0.014 per page, so a few instructors converting a few hundred
pages a week cost a few dollars). With open sign-up, accounts that signed themselves up can use at most
`OPEN_TIER_DAILY_SPEND_CAP_USD` ($4) of that cap a day, and the day's cap still binds them too. Set the provider's own monthly workspace limit as the hard stop. Railway has
a usage limit setting under billing (**confirm** on Hobby): set it a little above the estimate so a runaway
service cannot bill without bound.
