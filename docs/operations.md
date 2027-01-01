# Operations

What the running service does by itself, what it records, and what to do when something goes wrong.
It describes production, which runs on Railway. First deploy, variables, releases and rollback are in
[deploy-railway.md](deploy-railway.md).

**Something is wrong now?** Go to [When something goes wrong](#when-something-goes-wrong).

## What runs on a schedule

| What | When | Where |
|---|---|---|
| Aggregate, then purge | Hourly at minute 7 | The `cron` service: `readablestem ops cron` |
| Purge backstop | Hourly, first run 10 minutes after start | The worker thread in `web`. `purge_backstop_deleted` (WARNING) means it found overdue documents, so the cron is late |
| Database backup | Daily at 08:17 UTC | The `backup` service ("Backups and restore") |
| Outside check of `/readyz` | Asked for every 5 minutes | GitHub Actions, `uptime.yml` |
| Outside check of `/healthz/ops` and `/demo` | Asked for every 3 hours | The same workflow |
| Dependency updates | Monthly | Dependabot, one grouped pull request for each ecosystem |

`ops cron` needs only the database. If aggregation fails it still purges, then exits 1. Only a run in
which both worked records the `cron` heartbeat.

The same work by hand, from a machine that can reach the database (or redeploy the `cron` service from
its latest deployment):

```sh
export DATABASE_URL=postgresql+psycopg://...
uv run readablestem ops cron             # aggregate, then purge; prints counts only
uv run readablestem ops aggregate
uv run readablestem ops purge
uv run readablestem ops launch-check     # unfinished copy, demo, settings and spend limits
uv run readablestem ops storage-report   # what the space is used for ("Storage")
```

## Retention

A document's `retain_until` is set at upload: `RETENTION_HOURS` (24) later, 7 days when its owner chose
"Keep for 7 days", `OPT_IN_RETENTION_DAYS` (30) when they agreed to let ReadableSTEM look at the
results. Work by its owner moves the first two on; the 30 days run from the upload. Past that time every address of the document answers 404,
whether or not the purge has run yet.

A document kept for 24 hours and uploaded from January 8, 2027 (UTC; `retention.WAITING_KEPT_FROM`) does not lose them while it
waits to be converted. Each run of the purge ends by moving the `retain_until` of the documents still queued to 24 hours from
then, at most to 7 days after the upload, and logs how many (`waiting_kept`). For a part of a larger file, which may have
waited a day for its pages to be chosen, both are a day less: 6 days, and from January 9. The end of a conversion, with a result
or without, sets 24 hours from that moment. When no purge runs for a day, the documents that wait are deleted as those uploaded before that day are.

The purge deletes the upload, crops, result, HTML, kept exports, file name, review edits and step facts.
**Every deletion of a document goes through `ops.retention.delete_jobs`**, the "Delete now" button
included. It counts the content-free statistics of a finished document in the same transaction; a row
deleted any other way loses them without a trace. Deletion never waits for statistics: if counting
fails, the document is deleted anyway and added to `unaggregated_deleted`.

| What | Kept for | Defined in |
|---|---|---|
| Documents and everything made from them | 24 hours, 7 days or 30 days, as above | `config.py`, `web/retention.py` |
| A large file waiting for its owner to choose pages | `RETENTION_HOURS`; "Discard this file" deletes it at once | `web/pending.py` |
| The page that answers an upload of several files (names and numbers) | 1 hour | `web/upload_result.py` |
| Usage events | 400 days: an academic year and the start of the next | `events.EVENT_RETENTION_DAYS` |
| Problem reports | 30 days after closing, 180 days at most | `web/reports.py` |
| The day's counts of an account deleted today (a keyed hash of the address) | Until the next day's purge | `deleted_accounts` |
| Accounts, courses, notation, daily spend and quota | Until the account is deleted | |
| Error aggregates | For good; they hold codes and counts | `error_aggregates` |
| Erasure ledger: a SHA-256 of the user id and a time | For good; a restore needs it | `erasure_ledger` |
| Database backups | The last 6 daily dumps | `backupScript` in `.railway/railway.ts` |

Deleting an account (`ops.retention.erase_user`) deletes all of its rows at once. A deleted document or
account stays in the backups taken before, up to about a week. The privacy page promises each of these
times, and `web/retention.py` writes every sentence about a document's time from the settings. **Change
the privacy page before changing a number, and never keep more backups than it says.**

## Storage

Uploads are bytes in Postgres, on a 5,000 MB volume. Two caps keep it from filling (`web/storage.py`):

- **Per person**: `STORAGE_PER_USER_MB` (300), or `STORAGE_OPEN_TIER_MB` (250) for accounts made by open
  sign-up. An upload that would go over is refused with the advice to delete documents. A document stops
  counting at its deletion time. The cap is checked at upload only, and a conversion then stores several
  times the size of the upload.
- **Whole service**: `STORAGE_GLOBAL_MAX_MB`, by default 40% of `config.POSTGRES_VOLUME_MB`. Over it new
  uploads get a 503 page and `/healthz/ops` goes stale. It is 40% because the daily backup restores its
  dump on the same volume, which then holds the database twice, plus the write-ahead log. Raise it only
  with the volume.

After a purge a plain `VACUUM` makes the space reusable at once, but the files do not shrink, so the
volume's usage in Railway stays near its highest value. Judge by "Database size" on `/admin`. If the
volume keeps growing while that number is flat, the tables are bloated: run `VACUUM FULL blobs` in a quiet hour
(it locks the table and needs room for a copy).

`ops storage-report [--largest N]` prints the size of each table on disk and the bytes a finished
document takes, with random ids only. Use the tables for "how full is the volume" and the document
figures for "what does one document cost"; Postgres compresses large values, so they do not add up.

A finished document keeps the model's answers in `step_records` from `step_cache.ANSWERS_KEPT_FROM`, the
date the privacy page gives, so that converting it again does not pay for them twice. They go with
the document.

## Usage events

`events` (`web/events.py`) holds a user id, an event name, a document id, a category code and a number,
never content. The events outlive the documents on purpose: the deleted-document page uses them to tell
an owner what happened. `EVENTS_ENABLED=false` writes no new ones and turns off the questions after a
download. The upload fingerprint in them is keyed with `SESSION_SECRET`, so after a rotation the same
file looks new; nothing else changes.

`readablestem ops accuracy` prints, for each release, what reviewers did with its output: how many doubt
flags were false for each true one, decisions a rule required (counted apart), changes to things nothing
flagged (a floor, not an error rate) and decisions a page. A figure is shown only when it
draws on at least 5 accounts and 10 documents and no account supplies more than half of it. When exactly
one lane is withheld the next smallest is withheld too, or it could be worked out. Admin accounts and
the sample are left out.

## Accounts and support

**One account.** `readablestem ops lookup ADDRESS` prints its tier and state, today's use and spend, and its newest 50
documents as id, state, pages, error code, cost and dates. It prints no file name, title or text.
Each lookup is logged under the account's pseudonym.

**"This Google account is not the one linked"** (`subject_mismatch` in the log). When the recorded Google
account is wrong, for example because it was deleted and made again, run
`readablestem ops forget-google ADDRESS`. It forgets the recorded accounts, ends the sessions, and
records the next Google sign-in instead. **Make sure who is asking first: whoever holds the address next
gets the account.**

**Block** on the Admin page, or `readablestem users deny ADDRESS`. The person is signed out everywhere,
their queued and running documents stop with `access_removed`, and signing in again is refused.
`readablestem users unblock ADDRESS` restores the tier they had.

**Delete.** People delete their own account on the Account page. For someone who cannot sign in:
`readablestem users delete ADDRESS --yes`. It cannot be undone.

**Documents people let us look at.** `readablestem ops export-opted-in --out DIR` writes a folder for
each: result, crops and review labels, never the PDF, file name or address. The copies keep the
document's deadline, so run it again with `--prune DIR` to delete those past it.

## Open sign-up

With `SIGNUP_MODE=open` anyone with a Google or Microsoft account can sign in, under the limits in
[web.md](web.md), "Sign-up modes and access tiers". The Admin page shows the day's new accounts, the
spend of the open pool and the 20 biggest spenders by pseudonym (`u-` and the start of the user id).
Nothing mails you when a day fills up: look there, or search the logs for `signup_cap_reached`.

| To | Set on `web`, then redeploy | Effect |
|---|---|---|
| Stop new accounts | `MAX_NEW_ACCOUNTS_PER_DAY=0` | People who have an account carry on |
| Let in only invited people | `SIGNUP_MODE=allowlist` | Nobody new can sign in; nobody is signed out |
| Stop strangers' spending | `OPEN_TIER_DAILY_SPEND_CAP_USD=0` | Their uploads are refused and queued documents wait; invited people are unaffected |

Deleting an account does not give back its place in the day's count, and the same address coming back
that day finds its pages already used.

`holds_released` (WARNING) means money reserved by a process that died was given back. One after a deploy
is normal. A row of `spend_holds` older than a day while the worker runs is a bug.

## Step facts and the step report

When a document finishes, three tables keep where its time and money went, with codes, counts, seconds
and dollars only (`web/step_facts.py`). They are replaced when it is converted again and deleted with it. A
failed conversion keeps none.

- `job_calls`: one row for each model request, with step, page, model, tokens, dollars, seconds and outcome.
- `job_stages`: the wall time of each stage. The stages add up to the document's time, except
  `queue_wait`, which is before it. Call seconds do not add up to a stage, because requests run at the same time.
- `job_not_finished`: one row for each step that stopped early, how much it had done, and why.
  `work_budget` is a count of work and the same on every machine; `time_limit` is a clock, so another machine
  may get further; `memory_limit`; `cap_reached` is the document's limit on dollars or calls.

`readablestem ops step-report` sums them up by step, model and stage for the last 7 days (`--days N`,
`--last N`, `--job ID`, `--json`). Money spent by a try that was abandoned is in the document's cost but
not in the rows, and the report prints the difference. A percentile is the nearest rank, so with few
documents the p95 is the largest. The same facts are logged as `job_steps`, `job_stages` and
`job_not_finished`; `job_shadow` counts checks that raised and were skipped.

## Error aggregates

`error_aggregates` has a count for each UTC day, step and category, and outlives the documents.
`ops/aggregate.py` lists every category. The useful ones:

| Step | Category | Counts |
|---|---|---|
| `equation`, `figure`, `heading` | `status:…`, `check:<name>:<code>`, `reason:…`, `tier:…` | How items ended, which check failed, why a person was asked |
| same | `call:<model>:outcome:<outcome>` | Model calls by outcome |
| same | `review:<action>` | What reviewers did, counted when the document is deleted |
| same | `decisions:required` | Decisions asked of a person |
| `document` | `check:<name>:<code>` | Failed checks of the finished HTML |
| `job` | `status:…`, `error:<code>`, `latency:…`, `pages`, `cost_microusd` | Documents by outcome and time; `pages` and the cost are sums |
| `page` | `page_type:…`, `page_type_reason:…` | Kinds of page met |

Anything that does not look like a code is stored as `other`, so a bug cannot write a document's text
here. A rising `other` means some code sends something that is not a category. Two overlapping runs
never count a document twice.

Read them in the Postgres service's Data tab, or with `psql` through its public TCP proxy (remove the
proxy afterwards):

```sql
-- Most frequent failed checks in the last 7 days
SELECT step, category, sum(count) AS n FROM error_aggregates
WHERE day >= current_date - 7 AND category LIKE 'check:%'
GROUP BY step, category ORDER BY n DESC LIMIT 20;

-- Cost of a converted page, last 30 days
SELECT sum(count) FILTER (WHERE category = 'cost_microusd') / 1e6
       / nullif(sum(count) FILTER (WHERE category = 'pages'), 0) AS usd_per_page
FROM error_aggregates WHERE step = 'job' AND day >= current_date - 30;
```

## Logs

Every line on stdout is one JSON object with `severity`, `message` (the event's name) and `time` in UTC.
Filter on any key in the service's Logs panel or with `railway logs --service web --filter '...'`:

| Question | Filter |
|---|---|
| Anything wrong? | `@severity:WARNING OR @severity:ERROR` |
| Server errors | `@message:request AND @status:>=500` |
| Slow pages | `@message:request AND @latency_ms:>5000` |
| Documents that failed | `@message:job_failed` (add `AND @error_code:...`) |
| One document's time and money | `@message:job_steps OR @message:job_stages` with `AND @job_id:...` |
| Clean-up (`cron` service) | `@message:aggregate_done OR @message:purge_done OR @message:aggregate_failed` |
| Uploads refused | `@message:upload_rejected` (add `AND @code:...`) |

**A log line never holds document text or personal data.** The chain in `observability/logging.py`
enforces it for every logger, a library's too. It drops keys that name content (`text`, `latex`, `alt`,
`filename`, `email`, `url` and the like, in any spelling), replaces objects with a type marker, cuts strings at 200
characters, and logs an exception as its type and `file:line:function` entries without its message,
because a validation error quotes the text it rejected. Requests are logged by route template, never by path or query.

To log something, pass ids, counts and codes as fields: `web.logsafe.log_event` in the web app,
`get_logger(__name__).info("event_name", job_id=...)` elsewhere. Never build a message out of values, and
never pass document text under a neutral name: the filter knows names, not meaning. A new way to start the
server must pass `uvicorn_log_options()` to uvicorn, whose own handlers would print the sign-in callback's
address with its code.

## Health and alerts

| Address | Answers | Used by |
|---|---|---|
| `/healthz` | 200 while the process answers and the database answers a read | Railway, before a new deployment takes traffic |
| `/readyz` | 200, or 503 when one of four checks is not `ok` | `uptime.yml`, you |
| `/healthz/ops` | 200 `ok` or 503 `stale`, and nothing else, because it is public | `uptime.yml`, you |
| `/admin/health` and `/admin` | For admins: which of them is late, storage, queue, sandbox, worker | You |

`/readyz` names one word for each check: `database`, `database_write` (a write that changes nothing is
accepted within a second; pages can still read when it is not), `worker` (`stalled` after 6 minutes with no
sign of life) and `model_provider` (whether a key is set, not whether it works). A spent daily limit does not make the service "not ready".

`/healthz/ops` is stale when any of these holds (`web/health.py`, `ops/heartbeat.py`):

| Name on `/admin` | When |
|---|---|
| `backup` | No good backup for 26 hours |
| `cron` | No good `ops cron` for 150 minutes |
| `queue` | A document that could start has waited over 30 minutes. One held back by the day's money does not count |
| `failures` | More than 3 documents stopped on our side in the last hour |
| `storage` | The service's storage cap is reached |
| `model_service` | The model provider does not answer, or refuses the key or the account |
| `database` | The numbers could not be read |

**Alerts are GitHub's emails about failed runs of `uptime.yml`**, which does nothing unless the repository
variable `LIVE_URL` is set. Know its limits:

- The mail goes to **whoever last edited the cron lines of that file**, if their account has Actions
  notifications on. The person who should get the mail must commit any change to those lines.
- It is slow. GitHub starts only some of the runs: hours between two are normal, most of a day is
  possible. No outside monitor is set up.
- GitHub turns scheduled workflows off after 60 days with no commit to a public repository. The second
  job fails from day 51 to warn. Push a commit, or press "Enable workflow" under Actions, Uptime.

## Shutdown on a deploy

Railway sends SIGTERM to the old process once the new one is live, and SIGKILL 35 seconds later
(`drainingSeconds` in `.railway/railway.ts`). The app stops claiming documents, cancels running conversions, ends their
leases so that the new process takes them at once, and gives requests under way 25 seconds
(`GRACEFUL_SHUTDOWN_S` in `cli/serve.py`) to finish. It also waits for the answers to model requests already sent, until
25 seconds after the signal (`worker.ANSWERS_WAIT_S`): they are paid for, so their price is booked and the next
attempt gets them. The log line `answers_waited_for` says how many came and how many were left. **Raise
`drainingSeconds` before the other numbers, and lower it after**, or uploads are cut off. A conversion stopped this
way gives its attempt back, up to 3 times. One whose process
was killed is taken again when its lease runs out, and ends in `lease_expired` after three attempts.

## The conversion child

Each conversion runs in its own process, so a PDF that crashes, hangs or exhausts memory ends that
document only. The child gets `CONVERSION_MEMORY_MB` of address space (3072, plus twice the upload). Do
not set it below 1536: the table detector then hangs instead of failing. It is killed at the time limit,
on cancellation and at shutdown.

| Log line or error code | What it means and what to do |
|---|---|
| `conversion_crashed`, after `conversion_child_died` with a signal or exit code | A native library crashed on this file and will again. Keep the id. Reproduce with `readablestem convert` on a copy only if the owner agrees |
| `conversion_oom` | Out of memory twice, or over its own limit. Raise `CONVERSION_MEMORY_MB` only if documents that should fit are failing |
| `conversion_interrupted` | Killed from outside twice. Many at once: the host is short of memory; see what else ran. The owner can try again |
| `conversion_unavailable`, with `conversion_child_unavailable` or `conversion_child_check_failed` | The child cannot run at all: an import, a library, the table models at `TABLE_MODEL_DIR`. Every document fails until it is fixed. Check the image, then redeploy |
| `conversion_unavailable`, with `conversion_child_link_failed` | The worker and the child did not understand each other. If it repeats they run different code: redeploy |
| `conversion_child_retry` | Killed once and run again. Many mean the service is short of memory: give the service more, not the child |
| `result_too_large`, with `conversion_child_frame_refused` | The answer was over 400 MB, 128 MB in one message, or 64 MB or 1 million lists and objects of JSON: usually very many full-page pictures. The owner is told to split the file |
| `conversion_child_protocol` | The child sent something that is not the protocol, or did not read its answers. **Repeated on one account, treat it as an attack** ([security.md](security.md), "Every parser runs in a confined child") |
| `conversion_child_read_failed` | The link broke. The next line says how the document ended |
| `timeout`, `conversion_child_timeout` | The time limit. `conversion_child_died signal=24` is the limit on processor time |
| `conversion_child_unreaped` | A child did not die within 5 seconds of SIGKILL. Look at the host |
| `second_conversion_waits reason=memory` | Too little memory free (5 GB beside one document, 0.5 GB more beside each further one), so no document starts beside another. Nothing to do unless it is there most of the time |
| `page_ahead_failed` | The finished page could not be made ahead; the first view makes it, more slowly. Many at once: short of memory or processor |
| `file_not_made_next` | The student file could not be made right after a last answer or a new title. The next request for it tries again and shows the error to the person |
| `older_page_not_remade`, `older_facts_not_renewed` | After a release, an old document could not be brought up to date in advance. Many at once: the new code cannot read stored results. Look before people open them |
| `sample_file_not_used` | The sample made with the image is damaged or from other code. The app makes it itself; build the image again |

## Backups and restore

Documents live for a day, so a backup mostly protects accounts, courses and notation, counters,
statistics and opted-in documents. There is no point-in-time recovery: a restore can lose up to a day.
That is on purpose, because keeping more would break the privacy page's promise.

**The daily run** (`backupScript` in `.railway/railway.ts`) dumps the database to a `.part` file on its own volume, checks
that it is complete, restores it into the scratch database `restore_check`, compares tables and schema
version with the live database, and only then keeps the dump as `/backups/readablestem-<date>.sql.gz` and
records the heartbeat. It ends by deleting dumps older than 5 days, but never the newest good one.

**Check it** when `/admin` names `backup`, and now and then: the latest deployment's log should have
today's `backup_ok file=... tables=... alembic=...`. A failed run logs `backup_failed reason=...`:

| Reason | Look at |
|---|---|
| `dump`, `read_live` | The live database and `PGURL` |
| `gzip_test`, `dump_read`, `dump_incomplete`, `move` | The `/backups` volume: full, or the dump was cut short |
| `restore_prepare`, `restore`, `read_restore` | Room on the Postgres volume; the first error of the restore in the log |
| `no_tables`, `missing_tables`, `alembic_mismatch` | The dump does not match the live database, for example because a migration ran meanwhile |
| `heartbeat` | The dump is good, but `ops_heartbeat` could not be written |

### Restoring

This has not yet been done on production; note the date and the time it took here when it is. Restore
into a new database on the same server, never over the live one. Inside the `backup` service `$PGURL`
**is** the live database: never pipe a dump into it.

1. **Stop everything that writes.** Set `web` and `cron` to 0 replicas (Settings, Replicas, or
   `railway scale --service web <region>=0`).
2. **Save the erasure ledger**, if the old database can still be read:
   `psql "$OLD_DATABASE_URL" -c "\copy erasure_ledger to 'ledger.csv' csv header"`.
3. **Make an empty database.** `railway ssh --service backup`, then
   `psql "$PGURL" -c "CREATE DATABASE restored"`.
4. **Restore the dump into it**, in the same shell. On any error drop `restored` and start again.

   ```sh
   restored=$(echo "$PGURL" | sed 's#/[^/?]*\([?].*\)\{0,1\}$#/restored\1#')
   gunzip -c /backups/readablestem-<date>.sql.gz | psql -v ON_ERROR_STOP=1 "$restored"
   ```

5. **Erase again the people who deleted their account after the dump.** From a machine with the
   repository, through the Postgres service's public TCP proxy (add it for this, remove it afterwards),
   with `DATABASE_URL` set to the proxy's URL and the database `restored`:
   `uv run readablestem ops replay-erasures --ledger-csv ledger.csv`. Without a saved ledger leave the
   option out. It touches only accounts in the ledger, and running it twice is harmless.
6. **Check the copy**, with the same `DATABASE_URL`: `uv run readablestem ops backup-check`. It exits 1
   unless the schema is at this release's version (or newer), every table exists and an admin can sign in. It also prints
   the age of the newest document, which should match the day of the dump.
7. **Switch over.** Set `DATABASE_URL` on `web` and `cron` and `PGURL` on `backup` to the internal URL with
   the database `restored`. Set `web` and `cron` back to 1 replica.
8. **Purge at once.** Run the cron: the restore brought back documents that had already been deleted.
9. Sign in and look. Drop the old database after a day; until then it still holds its documents.

If the old database is lost, so are the ledger entries written after the dump, and the people who
deleted their account in that time are back. Nothing in the service can know who they are. If you have their
requests by email, run `readablestem users delete ADDRESS --yes` for each.

**A drill on any Postgres.** `readablestem ops restore-drill` dumps the database in `DATABASE_URL`,
restores it into a scratch database on the same server, runs the checks of step 6, compares row counts,
and removes the scratch database and the dump whatever happens. It needs the PostgreSQL client tools
(`--pg-bin DIR` if they are not on the path) and a user who may create databases.

## Sandbox probe

Uploaded TeX runs only while the sandbox has passed its probe on this machine. The web process runs the
probe in the background at start when LaTeXML is in the image (`SANDBOX_PROBE_AT_STARTUP`,
`SANDBOX_PROBE_TIMEOUT_S`). The answer is one log line, `sandbox_probe result=PASS` or `FAIL` with the
name and answer of each check, and the `sandbox` part of `/admin/health`. After a FAIL or a timeout the
pages no longer offer LaTeX and such an upload is answered with a 503. A redeploy runs it again.

By hand, on the deployed image, since a laptop says nothing about Railway:

```sh
railway ssh -s web -- readablestem ops sandbox-probe                    # exit 0 is PASS, 1 is FAIL
railway ssh -s web -- readablestem ops sandbox-probe --require-latexml  # also fails without LaTeXML
```

`backend=landlock` is the expected answer on Railway, which forbids the namespaces bubblewrap needs;
`READABLESTEM_SANDBOX_BACKEND=bwrap` or `landlock` tries only that one. The checks cover what the sandbox
must refuse (environment, files, network, writing outside its folder), its limits, and the child that parses
uploads. `sandbox_cgroup=unavailable`, `seccomp_mode`, `landlock_abi` and `fallback_unshare_net` are information and never fail it.
`landlock_step=` names the step that failed ([security.md](security.md), "Landlock backend").

**If it fails, set `FEATURE_LATEX_SOURCE=false`** until it passes. Never run LaTeXML without the sandbox.

## When something goes wrong

| Sign | Look at | Do |
|---|---|---|
| A failed `/readyz` run, or a crash or deploy notice | `@severity:WARNING` in the logs; the deployments list; the domain and its certificate | Roll back to the last good deployment (deploy-railway.md, "Roll back") |
| `/healthz` is 503, or `database: unreachable` | The Postgres service and its connection count. People see "Not available right now" | Bring Postgres back; see "Too many connections" |
| `database_write: failed` | A transaction that holds a lock, or a full volume | End the blocking session; free or grow the volume |
| `worker: stalled` or `stopped`, documents wait for ever, `/status` says conversions are paused | `worker_stalled_exit`, `worker_loop_error`, `lease_refresh_failed` | After 6 minutes the process ends itself, Railway starts a new one and the document is taken again. If it does not come back, redeploy `web`; then look for the call that hangs |
| `model_provider: no_key` | `ANTHROPIC_API_KEY` on `web` | Set it and redeploy |
| `model_service` stale, or many conversions with provider errors | `call:<model>:outcome:api_error`; the Anthropic Console | 429: the workspace's rate or spend limit. 400: a key outside a workspace needs `ANTHROPIC_WORKSPACE_ID`. 401: the key was revoked. Documents wait meanwhile |
| `error:budget_daily`, `claims_paused` | The day's spend against `DAILY_SPEND_CAP_USD` | Nothing: documents go on after 00:00 UTC. Raise the limit only on purpose. `budget_daily_share` is one account's own share |
| `cron` stale, a failed cron run, or `purge_backstop_deleted` | The `cron` service's deployments and logs | The backstop still deletes on time. Fix it, or run `ops cron` by hand. `aggregate_failed` names the error's type |
| `purge_done` missing for over an hour from both `source=cron` and `source=worker`, or `purge_backstop_failed` | Both services' logs | **A privacy incident.** Run `readablestem ops purge` by hand, then fix the cause |
| `unaggregated_deleted` above 0 | `aggregate_on_delete_failed` | Some statistics are lost; no document was kept |
| `backup` stale | `backup_failed reason=...` in the `backup` service | "Backups and restore". The last good dump is still there |
| `queue` stale | "Oldest waiting document" on `/admin`; `job_claimed` lines | With a stalled worker, as above. With no `job_claimed` lines, find out why nothing may be claimed. With many, the queue is only long: up to four documents convert at once, and more than one only when memory, money and length allow |
| `failures` stale | `@message:job_failed` and its `error_code` | "The conversion child" explains the codes; `store_failed` is the database. The owners can try again |
| `storage` stale | "Database size" on `/admin`; `ops storage-report` | Uploads resume after a purge has freed space. If the purge is late, run it. See "Storage" |
| Too many connections | `SHOW max_connections` | One web process uses at most 10, the cron and backup a few for a short time. Look for a tool or proxy left connected |
| No runs of the Uptime workflow | The Actions tab | "Health and alerts" |

When a page fails, the person sees a plain page with a way back and no detail; only the error's type is
logged. The page shown while the database is down is a static file, because the usual one looks up who is
signed in. A suspected security problem: [SECURITY.md](../SECURITY.md), and
[security.md](security.md), "Rotating the session secret".

What CI checks is in [development.md](development.md), "CI".
