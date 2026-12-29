# Operations

How the deployed app looks after itself, what it records, and what to do when something
goes wrong. It describes production, which runs on Railway. First deploy, rollback and
variables: [deploy-railway.md](deploy-railway.md).

## What runs on a schedule

| What | When | Where |
|---|---|---|
| Aggregate, then purge | Hourly at minute 7, the Railway `cron` service | `readablestem ops cron`: needs only the database, prints `aggregated_jobs=... jobs_deleted=...`, exits 1 if aggregation failed (after the purge ran) |
| Purge backstop | Hourly, the worker thread (first run 10 minutes after start) | `purge_expired` again, logged `purge_done source=worker`; `purge_backstop_deleted` (WARNING) if it found overdue jobs, i.e. the cron is late |
| Database backup | Daily at 08:17 UTC, the Railway `backup` service | `pg_dump` to a `.part` file, checked (gzip, completion line, restore into a scratch database, every table and the schema version present), then moved into the `/backups` volume; dumps older than 5 days are deleted (the last 6 are kept); logs `backup_ok file=... tables=... alembic=...`, or `backup_failed reason=...` and exit 1. Records the `backup` heartbeat. See "Backups and restore" |
| Failed cron or backup run, a stuck queue | `/healthz/ops`, checked from outside by GitHub Actions `uptime.yml` a few times a day | The backup and the cron each write a row of `ops_heartbeat` when they finish well; `/healthz/ops` answers 503 when the backup is older than 26 hours or the cron older than 150 minutes, a document that could start has waited 30 minutes, more than 3 stopped on our side in the last hour, or the model service does not answer or refuses the key or the account (which check failed is on the admin page, `/admin`), and the failed workflow run is emailed by GitHub. See "Health, readiness and shutdown". Railway's own deployments list still shows the failed run, and its project notifications can mail it (deploy-railway.md, "Logs and monitoring") |
| Deploy health check of `/healthz` | On every deploy, Railway | A new deployment takes traffic only once `/healthz` answers (timeout 300 s) |
| Outside-in check of `/readyz` | About 4 times a day, GitHub Actions `uptime.yml` (asked for every 5 minutes; "Health, readiness and shutdown") | Skips unless the repo variable `LIVE_URL` is set; a failed run is emailed by GitHub. This is the only check of `/readyz` |
| Outside-in check of `/healthz/ops` and `/demo` | A few times a day, GitHub Actions `uptime.yml` (asked for every 3 hours) | Same variable and the same email. GitHub turns scheduled workflows off after 60 days with no commit to a public repository ("Health, readiness and shutdown") |
| Dependency updates | Monthly, Dependabot | One grouped PR per ecosystem (uv, actions, Docker) |

The same tasks run by hand:

```sh
# On Railway: redeploy the `cron` service from its latest deployment (deploy-railway.md, "Cron"),
# or from a machine that can reach the database (prints counts only):
DATABASE_URL=postgresql+psycopg://... uv run readablestem ops cron
uv run readablestem ops aggregate
uv run readablestem ops purge
uv run readablestem ops launch-check      # unfinished copy, demo, baseline, settings and spend limits
uv run readablestem ops backup-check      # DATABASE_URL could run the app? ("Backups and restore")
uv run readablestem ops restore-drill     # pg_dump, restore into a scratch database, check, drop
```

`ops cron` exits 1 if aggregation failed, but only after the purge has run. After a run in which
both worked it records the `cron` heartbeat (`ops_heartbeat`); a run that failed records nothing,
so `/healthz/ops` goes stale 150 minutes after the last good one.
`readablestem ops replay-erasures` is for restoring a backup ("Backups and restore").

## Retention

Each job gets `retain_until` when it is uploaded: `RETENTION_HOURS` (24) later, 7 days later when
the instructor checked "Keep for 7 days" (or has it as their default on the Account page,
`users.keep_week_default`), or `OPT_IN_RETENTION_DAYS` (30) when they opted in. The hourly purge deletes every
job past that time together with everything derived from the document: the uploaded PDF,
the crops, the result JSON, the HTML, the filename, the review edits and the step facts
("Step facts and the step report"). It deletes the child rows itself and does not rely on
the database cascade alone.

Every sentence about retention is written in `web/retention.py` from the settings: the job page's
line that says when the document is deleted (`#retention-line`, with "Keep for 7 days" beside it), the notice that
names the new time after an action that moved it by an hour or more, the expired-document page and
the list's mark on a document with `LAST_HOURS` (6) or less left. A download restarts the clock
silently: it has no notice to put the time in.

Every deletion goes through `ops.retention.delete_jobs(session, job_ids)`: the hourly
purge, and the web app's "delete now" (`POST /jobs/{job_id}/delete` must call
`delete_jobs(session, [job.id])` in its transaction rather than `session.delete(job)`).
In the same transaction, before deleting, it aggregates a finished job that was not
aggregated yet (a user can review, download and delete within the hour, before the cron
runs) and counts the job's review actions. Deleting a row any other way loses those
counts without a trace.

Deletion does not wait for statistics. If counting fails at that point (an aggregation
bug, say), the job is deleted anyway and counted in `unaggregated_deleted`. A non-zero
value there means some counts are missing; it never means a document was kept.

What survives deletion: accounts (the allowlist, and with open sign-up the people who signed
themselves up, until they delete them or an admin does), the daily spend and quota counters, the
content-free aggregates below, the usage events (next section), and database backups. A
backup holds every document that existed when it ran, so a deleted document stays in the
backups taken before its deletion until they are dropped. The `backup` service takes one
dump a day and keeps the last 6, and there are no point-in-time-recovery logs, so that is up
to about a week after the purge (deploy-railway.md, "As deployed"); the privacy page says so
("about 6 days", "up to about a week") and has to keep saying so if the schedule changes.

### How much the uploads weigh

An upload is stored in Postgres as bytes until its job is deleted: up to `MAX_UPLOAD_MB` (50) for
a document and up to `MAX_LARGE_UPLOAD_MB` (100) for a large file waiting for its pages (2 a
person), which were 20 and 30 before 2026-11-03. The database is on a 5000 MB volume
(`.railway/railway.ts`, `postgresVolume`), so two caps keep it from filling (`web/storage.py`):

- **Per person**: `STORAGE_PER_USER_MB` (300) for invited people, `STORAGE_OPEN_TIER_MB` (250) for
  accounts made by open sign-up. It counts everything of theirs that is not past its deletion
  time: source PDFs, crops, the HTML and result, and kept large files. A new upload that would
  go over is refused with "You are storing N MB of the M MB you can keep" and the advice to delete
  documents; no pages are taken. Open sign-up makes up to 100 accounts a day, so the person cap
  alone is not enough (100 x 250 MB is 25 GB): the global one is the bound.
- **Whole service**: `STORAGE_GLOBAL_MAX_MB` (2000, 40% of the 5000 MB volume) of database
  (`storage.database_bytes`): every table and index, so results, step records, events and
  documents past their time that the purge has not deleted yet count as well as uploads; the
  room a purge frees inside the upload tables (reused by new rows, kept by the file) does not.
  Over it new uploads get a 503 page ("Uploads are paused while storage catches up", logged as
  `upload_rejected code=storage_full`) and `/healthz/ops` answers 503 (`/admin/health` names `"stale": ["storage"]`
  and gives `"storage": {"stored_mb", "limit_mb", "full"}`; `/admin` shows it as "Database
  size"); the GitHub uptime job reads the status code. Why 40% of the volume: the daily backup
  restores its dump into a second database on the same volume (`restore_check`), so the volume
  holds the database twice for those minutes, plus the write-ahead log. Raise it only with the
  volume (`config.POSTGRES_VOLUME_MB`; `allowOnlineResize` is on), and set the three variables in the
  Railway `web` service (declared in `webOnlyVariables`).

**How retention frees space, and how fast.** A person's documents stop counting toward their
own cap at `retain_until` (`RETENTION_HOURS` after the person last worked on it, 24 by default),
before the purge runs; the service's cap counts them until the purge deletes them, so uploads
refused by it resume at the next purge (the 503 asks for an hour). The hourly cron (minute 7) then deletes the rows (`blobs`, `pending_uploads`, `jobs`: the large
bytes are in `blobs.content` and `pending_uploads.content`, deleted with their rows, and
Postgres deletes their TOAST rows with them), and when it deleted anything it runs a plain
`VACUUM` of those three tables (`ops.retention.vacuum_after_purge`, log `vacuum_done`). That
makes the space reusable by new uploads at once, instead of after autovacuum's 20% of dead
rows, and returns empty pages at the end of a file to the volume. It does not shrink the
files: **the volume's usage in Railway's Metrics stays near its high-water mark**, which the
global cap keeps bounded; the live data is what the cap counts (`/admin`, "Database size").
If the Metrics number keeps rising while that is flat, that is bloat: run `VACUUM FULL blobs` in a quiet hour
(it locks the table for its length and needs room for a copy), or `pg_repack`. After a burst
the stored total falls by what was uploaded 24 hours earlier, an hour at a time. A person can
free their own space at once by deleting documents ("Delete" on My documents).

Every daily backup copies what is stored that day, so look at the `backup` volume too.

### Where the bytes are: `ops storage-report`

`uv run readablestem ops storage-report [--largest N]` prints, from the database alone (sizes
and random ids, nothing of a document's content): the bytes on disk of each table with its
indexes and large values; on Postgres a row for the database's own catalogs, so the rows add
up to `pg_database_size` (99.9% on a 60-document test database; on SQLite the total is the
file's pages and the tables come from `dbstat`); and, for finished documents, the median, 90th
percentile, largest and total bytes per document split into upload, crops, HTML, result, step
records, what was kept of an earlier version for carrying decisions over, and kept exports, with the N largest documents by id.

The per-document figures are the document's content bytes (the same terms as the per-person cap
above, plus step records and the Word, EPUB and Canvas files kept after a download, which the
cap leaves out because they can be made again). The table figures are what is on disk, and Postgres compresses large
HTML out of line, so the document totals can add up to more than the tables do. Use the tables
for "how full is the volume" and the per-document figures for "what does one document cost".

**What a document stores** (measured 2026-11-19 on fourteen documents of up to 100 pages): 24 KB to 1.4 MB a
page, the most for scanned pages, and 140 MB for the largest document (100 scanned pages). From 2027-01-04 (`step_cache.ANSWERS_KEPT_FROM`, the day the privacy page gives) a finished job
keeps the model's answers about its pages in `step_records` until the document is deleted, so that converting it
again, or converting another document with the same page, does not pay for them twice: 1.5 to 2.8 KB a page (measured 2026-12-26 on three corpus documents of 1, 2 and 6
pages). Its other step records are deleted when it finishes (`forget_steps`) unless a Try again could improve it. The
per-person cap does not count step records; the whole-service cap does.

*No per-job cap.* A cap that refuses none of these with a margin of four would be 560 MB a job, above a
person's whole allowance (`STORAGE_PER_USER_MB` 300; 250 for the open tier), so it would never refuse
anything the person's cap lets through, and there is none. What the person's cap does not count is the
growth after the upload: `storage.check_room` adds the incoming upload only, and a conversion then stores
3 to 14 times the upload.

### Large files waiting for their pages

A PDF over the page or size limit is kept as a `pending_uploads` row (`web/pending.py`, docs/web.md
"Large files in parts") while its owner chooses which pages to convert. It is a copy of the
upload, so it follows the same promise: `retain_until` is `RETENTION_HOURS` after it was
made, the same hourly purge deletes it (`ops.retention.purge_pending`, logged as
`pending_deleted` in `purge_done`), "Discard this file" deletes it at once, and so does
`erase_user`. Past its time it answers 404 before the purge runs. The sample document
(`web/sample.py`) is an ordinary finished job with `is_sample` set, deleted by the same clock.

### Answers to uploads of several files

The page that says what became of the files of one upload (`web/upload_result.py`, docs/web.md
"Several files in one upload") is a row of `upload_results`: file names and numbers, no document
content. It is document-derived all the same, so `retain_until` is an hour after it was made, the
hourly purge deletes it (`ops.retention.purge_upload_results`, logged as `results_deleted` in
`purge_done`), `erase_user` deletes the person's, and past its time it answers 404.

### Usage events

`events` (`web/events.py`, docs/web.md "Usage events") holds content-free, pseudonymous
usage events: a user id, an event name, a job id, a category code and a number (a
`decision_outcome` row has eight short codes from closed lists in place of the code). They
outlive the jobs they mention on purpose (the beta's measures span weeks, and the
deleted-document page uses them to tell an owner what happened), but not for ever:

- **400 days** (`web.events.EVENT_RETENTION_DAYS`). The same hourly purge, after the jobs,
  deletes every event older than that (`ops.retention.purge_old_events`, one DELETE on
  the indexed `created_at`) and logs the number as `events_deleted` in `purge_done`.
  Why 400: a whole academic year and the first weeks of the next, so a course taught
  again can be compared with its first run and the four-week return rate measured all
  year. Changing it means changing the privacy page, which names the number.
- **With the user.** `readablestem users delete` (`ops.retention.erase_user`) deletes all of
  a person's events at once.
- **Problem reports** (`reports`). The same hourly purge deletes a report 30 days after it was
  closed (`reports.CLOSED_DAYS`, `ops.retention.purge_closed_reports`) and every report 180 days
  after it was made, closed or not (`reports.MAX_DAYS`, `purge_old_reports`); the count is
  `reports_deleted` in `purge_done`. Erasing the sender deletes theirs. The privacy page names
  both numbers; change them in `web/reports.py` only.
- **Off.** `EVENTS_ENABLED=false` writes no new events (and turns the two questions after
  a download off); events already kept follow the rules above.

The upload fingerprint in `uploaded` events is keyed with `SESSION_SECRET`: rotating the
secret makes the next upload of a file look new (a missed `reuploaded`, nothing else).
`/admin` shows the counts per day and per pseudonymous person: review writes, decisions that
stand (the outcome counts net of undo) and documents reviewed, and nothing finer.

### Accuracy in use

`readablestem ops accuracy` prints what reviewers did with each release's output, newest
release first, from the `decision_outcome` events (`web.events.outcome_cells`, grouped in SQL;
nothing is copied anywhere, so an erased account and events past 400 days drop out at once).
A release stored with a profile hash (`0.5.11+0123456789ab`) is its own table. Per lane
(`web.events.LANES`) and for all lanes:

- **False flags per true flag**, over doubt flags only: a doubt flag is false when it was
  kept and true when it was edited, replaced, rejected, removed or added. "Of which kept in
  bulk" are the false ones kept by a group write.
- **Required by a rule**, on its own line and never in that ratio: decisions a rule asks for
  whatever the readers say, and how many of them changed something.
- **Not classified**: a flag whose source has no class in `web.events.SOURCE_CLASSES` yet.
  Until a source is there, every flag is unclassified and no ratio is printed; the table of
  sources of WS8.22 fills it in.
- **Found by a reviewer with no flag**, per 100 pages: edits, replacements, removals and
  additions of something nothing flagged, with "added by hand" beside it. It is a floor, not
  the error rate: it counts only what a reviewer found.
- **Decisions per page**, the median over the documents that were reviewed.

A cell is printed only when it draws on at least 5 accounts and 10 documents and no one
account supplies more than half of its decisions or pages; otherwise it says "too few to show"
and how many more accounts it needs, and its counts still go into "All lanes". When exactly one
lane is withheld the next smallest is withheld with it. Admin accounts and sample documents
are left out of every count. The command applies this rule for whoever runs it. With
`EVENTS_ENABLED=false` it says there are no numbers from use. The pages counted are those the
`uploaded` event recorded for the documents with outcomes.

### Looking up one account for support

`readablestem ops lookup ADDRESS` (`ops/support.py`) prints one account: its tier and state,
today's pages and re-reads, what it has cost today and in all, its documents (the newest 50)
as rows of an id, a state, pages, an error category, a cost and two dates, and the three review
figures `/admin` shows for it (review writes, decisions, documents reviewed). It prints no file
name, title or document text, and no review outcome by kind, reason or document, so it is not
a way around the small-count rule above. Each lookup is logged as `support_lookup` with the
account's pseudonym, never the address. Exit code 1 when nobody has that address.

`readablestem ops forget-google ADDRESS` is the cure for a person refused with "This Google account
is not the one linked" (`subject_mismatch` in the log) whose recorded account is wrong: one that
came from a linked address an admin removed before 0.5.36, or a Google account that was deleted
and made again. It forgets the account's recorded Google accounts and ends its sessions; the next
Google sign-in on each of its addresses is recorded instead. Make sure who is asking first: whoever
holds the address next gets the account.

### Step facts and the step report

When a job ends `done`, the worker keeps what it took of the models and of the clock
(`web/step_facts.py`), in the transaction that stores the result:

- `job_calls` has one row for each request the job sent to a model: the step, the page,
  the model, the tokens (input, input read from the provider's prompt cache, input written
  to it, output, reasoning), the dollars, the seconds the request took, which try it was,
  whether the fallback model answered and how it ended.
- `job_stages` has the wall seconds of each stage of the job, in order: `queue_wait`,
  `start_up`, the stages of the conversion (`layout`,
  `image_pages`, `steps`, `assemble`, `checks`; a LaTeX source has
  `source` in place of the first four) and `store`.
- `job_not_finished` has one row for each step that stopped before it had done all of its
  work: the step, the page (empty for a step over the whole document), a reason code and
  how many units of its work were done out of how many there were. The reasons are
  `work_budget` (it did the count of work it is allowed, the same on every machine),
  `time_limit` (a clock stopped it, so another machine may have got further),
  `memory_limit` and `cap_reached` (the job's limit on dollars or on model calls). Written
  today: `equation`, `table` and `figure` when the job's limit stopped the steps (elements
  done of elements); `image_page`, one row for each page the limit kept from being read;
  `page_type`, one
  row for each page that was typed without its ink because its ink analysis stopped
  (`work_budget` when a count of work ran out, the same on every machine; `time_limit` when
  the clock guard against a hang fired; such a page may be handwriting that was not seen as
  handwriting); `ink_strokes`, one row for each handwritten page whose strokes were not read
  for its pictures, for the same two reasons; `table_search`, one row for each page whose
  search for tables was cut short because the document's CPU time for it had run out
  (`time_limit`; a page whose search could not be made at all has the notice and no fact; a table there may be read as text, and the job page says which pages:
  tables.md, "Which pages are looked at").
  `web.step_facts.not_finished(session, job_id)` is the one place a page or a count reads
  them, and each is also a `job_not_finished` log line.

All three hold codes, counts, seconds and dollars only: no text of the document, no file
name and no user id. They are replaced when the job is converted again and deleted with the
job. A job that failed keeps none.

There are two kinds of seconds, and they do not add up to each other:

- **Stage seconds** divide the job's wall time, from the worker taking it to the result
  being stored. They add up to that time. `queue_wait` is the wait before it, from
  the job's last move into the queue, and is outside the sum. `start_up` is the part of the conversion call that is outside the conversion's
  own stages: starting the conversion process, loading its code, and passing the file in
  and the result out.
- **Call seconds** are how long each request to a model took. The `steps` stage sends
  several requests at once, so the call seconds of a job add up to more than its `steps`
  stage. When answers come from a recording (the workflow tests), the call seconds are
  the ones the recording was made with, and the stage seconds are those of the replay.

The rows are the calls of the conversion that was stored. An answer reused from an earlier
try of the same job (`step_records`) keeps the figures of the request that made it; one taken from
another document of the same person has no row. Money
spent by a try that did not finish and whose answers were not reused is on `jobs.cost_usd`
only, so the settled dollars can be more than the steps' dollars, and the report prints
the difference.

`readablestem ops step-report` prints the report (`ops/step_report.py`) over the jobs
finished in the last 7 days (`--days N`), the newest `--last N` of them, or the jobs named
with `--job ID` (repeatable); `--json` gives the same figures as JSON. The sample document
is never counted. It prints:

- by step and model: calls, failed calls, calls a page, input, cached input and output
  tokens a page, the share of input read from the prompt cache, the p50 and p95 seconds
  of one call, the p99 dollars of one call and the dollars a page;
  the dollars leave out calls charged at their reservation because no usage came back; the
  report counts those apart ("charged at their reservation, no usage came back");
- by stage: the p50 and p95 seconds of a job and of a page, and the stage's share of the
  wall time of the jobs that have it;
- in all: dollars and calls beside what the job rows settled, the cache share, and the p50
  and p95 seconds a page.

A percentile is the nearest rank, so with few jobs the p95 is the largest value. A page is
a page of a job (`jobs.page_count`), whether or not the step ran on it. The admin page
shows the totals for the newest 50 documents of the last 7 days under "Model work of
recent documents".

The same facts go to the log when the job is stored: one `job_steps` line for each step
and model (`calls`, `failed`, `input_tokens`, `cached_input_tokens`, `output_tokens`,
`cache_read`, `call_s_p50`, `call_s_p95`, `cost_usd`), one `job_stages` line with
`pages` and a `<stage>_s` field for each stage, and one `job_not_finished` line for each
step that stopped early (`step`, `page`, `reason`, `done`, `of`).

A check the conversion skipped because it raised (the conservation check, docs/layout.md)
adds one `job_shadow` line a job: its `step` and `failed`, the number of skips. The count is
in the log only, not in a table: it is read over many jobs. The job finished without the
check.

## Error aggregates

`error_aggregates` has one row per (UTC day, step, category) with a count. The day is the
day the job finished. Fixes are counted as the pipeline left them, even if a reviewer
acted before the hourly run: a review rewrites the stored result, so each fix's status is
read from the `before` snapshot of its earliest review. Categories:

| Step | Category | Counts |
|---|---|---|
| `equation`, `figure`, `heading` | `status:<status>` | fixes by status (`accepted`, `needs_review`, `abstained`, `failed`) |
| same | `check:<check name>:<code>` | failed checks, e.g. `check:latex.allowed_commands:unknown_command` |
| same | `reason:<code>` | `Fix.reason`, e.g. `reason:low_confidence`, `reason:budget_daily` |
| same | `call:<model>:outcome:<outcome>` | every model call attempt, e.g. `call:gpt-6-luna:outcome:timeout` |
| same | `call:fallback` | calls made on the other model after a failure |
| same | `call:escalated` | fixes re-asked on a different model without a failure (none since 2026-12-05, when the main model began reading every equation first; it counts results stored before; the models are in `config.py`) |
| same | `review:<action>` | reviewer decisions (`accept`, `edit`, `reject`), counted when the job is deleted, because reviews can happen until then |
| same | `tier:<tier>` | fixes by review tier as the pipeline left them (`required`, `optional`, `none`; `Fix.review`) |
| same | `tier:<tier>:<reason>` | why each required or optional fix has its tier: each failed check that asks (for an optional fix, each note), its `Fix.reason`, `heading.repeated_label` for a member of a group of repeated headings, or `below_accept` when only the confidence held it back (a figure only in results stored before 2026-12-22) (`core.triage.tier_reasons`) |
| same | `decisions:required` | decisions the pipeline asked a person for: one per required fix, but one per group: places of a page with the same doubt and the same answer, pages kept as images for one reason, repeated headings of a result stored before 2026-12-05 (`sum(decisions:required) / sum(pages)` is the review load per page) |
| same | `aggregate:checks_edited` | fixes whose checks could not be counted: a reviewer's edit replaced them before aggregation ran (a heading edit keeps them; checks in the earliest `before` snapshot are counted when it has them) |
| `equation`, `figure`, `canary` | `verify:*`, `decisions:*`, `claude:*` | rows written before 2026-12-14 by a second automated check and its daily canaries, both removed (ADR 0005); they stay in the table and nothing reads them |
| `document` | `check:<check name>:<code>` | failed static checks of the output HTML (`DocumentResult.html_checks`), e.g. `check:heading.order:skipped_level` |
| `job` | `status:done`, `status:failed` | finished jobs |
| `job` | `error:<code>` | `Job.error_code`, e.g. `error:encrypted`, `error:handwritten`; on done jobs the outcome code (`error:budget_daily`, `error:pages_not_converted`; `error:scanned_pages` before page types) |
| `page` | `page_type:<kind>` | analyzed pages of a job by page type (`born_digital`, `handwritten_ocr`, `scan_ocr`, ...; `pipeline.page_type`, docs/layout.md "Hidden text and page types"): the signal for whether handwriting and scans are common enough to matter |
| `page` | `page_type_reason:<code>` | their content-free reason codes (`invisible_text`, `text_covered`, `ocr_font`, `ink_writing`, `hidden_ratio`, `text_not_covering_content`, `ink_not_analysed`, `drawings_over_cap`, ...) |
| `job` | `pages` | pages of done jobs (a sum, not a count of jobs) |
| `job` | `cost_microusd` | model spend of done jobs in millionths of a dollar (a sum): `sum(cost_microusd) / sum(pages) / 1e6` is the production cost per page |
| `job` | `latency:lt60s` ... `latency:ge600s` | done jobs by conversion wall time (buckets 60, 120, 300, 600 s) |
| `job` | `aggregate:invalid_result` | stored results that no longer parse (schema drift) |

Every part of a category must look like a code (lower case letters, digits, `_ . -`, at
most 48 characters). Anything else is stored as `other`, so even a bug that puts text in
a check code cannot write that text into this table. A rising `other` count means some
code upstream is emitting something that is not a category code.

Aggregation is idempotent: a job's counts and its `aggregated` flag are written in one
transaction, and on Postgres the job rows are locked with `FOR UPDATE SKIP LOCKED`, so two
overlapping cron runs never count a job twice.

Reading them (the Postgres service's Data tab in the Railway dashboard, or `psql` through
Railway's public TCP proxy, which you remove afterwards):

```sql
-- Most frequent failed checks in the last 7 days
SELECT step, category, sum(count) AS n
FROM error_aggregates
WHERE day >= current_date - 7 AND category LIKE 'check:%'
GROUP BY step, category ORDER BY n DESC LIMIT 20;

-- Share of equation fixes needing review, per day
SELECT day,
       sum(count) FILTER (WHERE category = 'status:needs_review')::float
         / nullif(sum(count) FILTER (WHERE category LIKE 'status:%'), 0) AS review_rate
FROM error_aggregates WHERE step = 'equation' GROUP BY day ORDER BY day;

-- Review load: required decisions and optional notes per converted page, last 30 days
SELECT sum(count) FILTER (WHERE category = 'decisions:required')::float
         / nullif((SELECT sum(count) FROM error_aggregates
                   WHERE step = 'job' AND category = 'pages' AND day >= current_date - 30), 0)
         AS decisions_per_page,
       sum(count) FILTER (WHERE category = 'tier:optional')::float
         / nullif((SELECT sum(count) FROM error_aggregates
                   WHERE step = 'job' AND category = 'pages' AND day >= current_date - 30), 0)
         AS optional_per_page
FROM error_aggregates WHERE day >= current_date - 30;

-- Model reliability: outcomes per model
SELECT category, sum(count) FROM error_aggregates
WHERE category LIKE 'call:%:outcome:%' GROUP BY category ORDER BY 2 DESC;

-- Production cost per converted page, last 30 days
SELECT sum(count) FILTER (WHERE category = 'cost_microusd') / 1e6
       / nullif(sum(count) FILTER (WHERE category = 'pages'), 0) AS usd_per_page
FROM error_aggregates WHERE step = 'job' AND day >= current_date - 30;
```

`readablestem ops export-opted-in --out DIR` is how to look at the documents people opted in ("Also
let ReadableSTEM look at the results"): one folder per finished document with its result, crops and
review labels, never the PDF, the file name or the owner's address. The copies keep the job's
deadline, so run it again with `--prune DIR` to delete those past it.

## Logs

Every line on stdout is one JSON object. Railway's log viewer and CLI treat each key as an
attribute you can filter on (`@key:value`); `severity`, `message` and `time` (UTC) are always
there.

```json
{"method": "POST", "route": "/jobs/{job_id}/review", "status": 303, "latency_ms": 41,
 "logger": "readablestem.http", "time": "2026-10-07T18:02:11.204518Z",
 "severity": "INFO", "message": "request"}
```

Useful filters for the service's **Logs** panel or `railway logs --service web --filter '...'`
(syntax: docs.railway.com/observability/logs; `severity` is an ordinary attribute here):

| Question | Filter |
|---|---|
| Anything wrong? | `@severity:WARNING OR @severity:ERROR` |
| Server errors | `@message:request AND @status:>=500` |
| Slow pages | `@message:request AND @latency_ms:>5000` |
| What a job took of the models and the clock ("Step facts and the step report") | `@message:job_steps OR @message:job_stages OR @message:job_not_finished OR @message:job_shadow` (add `AND @job_id:...` for one job) |
| Hourly cleanup (cron service) | `@message:aggregate_done OR @message:purge_done OR @message:aggregate_failed OR @message:aggregate_on_delete_failed` |
| Handwritten and scanned PDFs refused at upload (they never become jobs, so the `page_type` aggregates cannot count them) | `@message:upload_rejected AND (@code:handwritten OR @code:handwritten_no_text OR @code:scanned OR @code:scanned_ocr)` |

### What can never be in a log line

Logs are about the system, not the documents. The chain in
`observability/logging.py` enforces it for every logger, ours or a library's:

- Keys that name content or personal data are dropped: `text`, `latex`, `mathml`, `alt`,
  `html`, `filename`, `email`, `content`, `caption`, `context`, `prompt`, `speech`,
  `title`, `name`, `body`, `path`, `url`, `query`. Also in the plural (`emails`), as a
  word inside a longer key (`alt_text`, `admin_emails`, `contextText`), at the end of a
  key without separators (`alttext`, `doctitle`), and in any spelling (`MathML`, `LaTeX`,
  `file_name`, `fileName`). Keys starting with `_` get no exemption. `prompt_version` is
  the one allowed exception.
- Values must be plain data. Objects become a type marker (`"<Element>"`), so a model or
  a path cannot leak through its `repr`. Strings are cut at 200 characters.
- Exceptions are logged as `error_type` plus a `stack` of `file:line:function` entries.
  The message is dropped: a pydantic error on model output quotes the LaTeX it rejected.
- Below WARNING, only `readablestem.*`, `uvicorn.error` and alembic's migration logger are
  written. Libraries that log URLs with query strings or request bodies at INFO or DEBUG
  (the OpenAI SDK's `httpx2`, `httpx`, SQLAlchemy) stay quiet even with `LOG_LEVEL=DEBUG`.
- Uvicorn's access log is off; `RequestLoggingMiddleware` logs the route template
  (`/jobs/{job_id}`), never the path, query string or headers.

Wiring it into the web app: call `configure_logging(settings)` in `create_app`, and
start uvicorn with `uvicorn.run(..., **uvicorn_log_options())` (that is,
`log_config=None, access_log=False, ws="none"`; uvicorn logs the address of every
WebSocket attempt, and the site has none; with this it writes two fixed warnings,
"Unsupported upgrade request." and "No supported WebSocket library detected", which need
no action). Nothing else needs to call it in the server process. Uvicorn's default
`log_config` would install plain-text handlers that print the full path and query string
(the OAuth callback's `?code=...`) and tracebacks with their messages;
`configure_logging` routes uvicorn's records through the chain above and drops its
access lines whether uvicorn configures logging before or after it, but until
`configure_logging` has run at all, uvicorn's handlers are the only ones there.

Writing a log line:

```python
from readablestem.observability.logging import get_logger

log = get_logger(__name__)
log.info(
    "fix_done",
    job_id=job.id,
    element_id=fix.element_id,
    status=fix.status,
    reason=fix.reason,
    cost_usd=fix.cost_usd,
)
```

Pass ids, counts and category codes as keyword fields. Do not build a message string
out of values, and never pass document text under a neutral key name: the filter catches
names, not meaning.

Code on a standard-library logger (the web app and worker use `web.logsafe.log_event`
and `log_exception`; the OpenAI and Anthropic clients log `model_call`, `model_call_retry` and
`model_call_retry_skipped`) goes through `observability.logging.log_fields`: the message
is the event name alone and the fields become top-level keys, so
`@message:job_failed AND @error_code:internal_error` or
`@message:model_call AND @code:project_spend_limit_exceeded` work as written. `longest_silence_s` on
Claude's `model_call` is the longest wait for the next event, or for the end, of a streamed answer (pings
are not seen, so they count as silence). A call that went well is logged at INFO when that was 30 s or more,
so `@message:model_call AND @outcome:ok` counts them; the others only with `LOG_LEVEL=DEBUG`. `log_exception` adds `error_type` and `stack`, as the chain does for
`exc_info`.

## Health, readiness and shutdown

| Endpoint | Answers | Used by |
|---|---|---|
| `GET /healthz` | `{"status":"ok"}` when the process answers and a `SELECT 1` works, else 503 | Railway's deploy health check (`.railway/railway.ts`); the Dockerfile's HEALTHCHECK for local Docker |
| `GET /readyz` | 200 `{"status":"ready","checks":{...}}`, or 503 `not_ready` when any check is not ok | GitHub `uptime.yml` about 4 times a day; you, with `curl` |
| `GET /healthz/ops` | 200 `{"status":"ok"}`, or 503 `{"status":"stale"}`: the status word and nothing else, so it says no task, setting or number to someone who is not signed in | GitHub `uptime.yml` a few times a day, which reads the status code; you, with `curl` |
| `GET /admin/health` | Admin only. The same status code with the detail: `{"status", "stale": ["backup"], "storage": {"stored_mb", "limit_mb", "full"}, "sandbox": {...}}`; `stale` names only the tasks that are late (`database` if the table could not be read, `storage` while full). The admin page shows the same under "Scheduled tasks, storage and sandbox" | you, signed in as an admin |

`/readyz` has four checks, each one word and never a setting's value (so no key, URL or
model name can leak): `database` (`ok`, `unreachable`), `database_write` (`ok`, or `failed`
when a write that touches no data is not accepted within 1 second, as when another connection
holds the write lock: pages that only read still work then), `worker` (`ok`; `disabled` when
`RUN_WORKER=false`; `stopping` after SIGTERM; `stopped` if one of its threads died; `stalled` if
one of them, or the conversion it runs, has shown no life for six minutes; `not_started`),
`model_provider` (`ok`; `no_key` if the selected provider's key is empty; `unpriced_model`;
`fake` with `FAKE_MODELS`). A spent daily cap is not "not ready": the service is working
and says so on `/status`.

`/healthz/ops` says the scheduled tasks ran. The `backup` service and `readablestem ops cron`
each upsert one row of `ops_heartbeat` (name, `last_ok_at`, a short note of counts) when they
finish well; the endpoint answers 200 while the backup is fresher than 26 hours (a day and two
hours of slack) and the cron fresher than 150 minutes (two missed runs), and while the queue
moves: no document a worker could start now has waited more than 30 minutes since it last went
into the queue (`queue`, `jobs.queued_at`; a document held back by today's budget or the open
pool does not count) and no more than 3 conversions stopped on our side in the last hour (`failures`: `timeout`, `lease_expired`,
`conversion_unavailable`, `conversion_interrupted`, `store_failed`, `internal_error`,
`model_not_configured`; `web.health.queue_numbers`). `/admin` and `/admin/health` show the two
numbers. The migration that makes the table
seeds both names with the time it ran, so the first deploy does not start with the check failing;
a task that never reports goes stale on schedule. A task with no row at all counts as late. It is public and content-free like `/readyz`, with no rate limit of its
own (a read of two rows), and it is not in the access log (`logging._QUIET_ROUTES`).

**Alerts without a vendor** (`.github/workflows/uptime.yml`, needs the repository variable
`LIVE_URL`). GitHub emails a failed scheduled run to the user who last edited the cron lines of
`uptime.yml` (not necessarily the repository owner; Settings > Notifications > Actions, for that
account). Whoever should get the mail should be the one who commits any change to those lines. One job calls `/readyz` (with two retries), a second calls `/healthz/ops` and `/demo` and fails on
a 503 (the admin page and `/admin/health` name the stale task); each failed run sends a mail until
it is fixed. Two limits to know:

- **It is a slow alarm.** The schedule asks for `/readyz` every 5 minutes and for the second job every
  3 hours, but GitHub starts only a few of them: in the 200 runs from 2026-11-19 to 2026-12-26 the time
  between two runs was 218 minutes in the middle case, 9 hours in one of ten and almost 21 hours at
  worst. So an outage can last most of a day before a mail says so. An outside monitor that reads the
  two public addresses every few minutes would close this; none is set up.

- GitHub **disables scheduled workflows in a public repository after 60 days with no commit** (it
  mails a notice when it does). With no commits there are no checks and no alerts. After a long
  quiet spell open the Actions tab, choose "Uptime", and press "Enable workflow", or push any
  commit. Dependabot's monthly PRs keep it alive only once merged.

When the 503 names `cron`: look at the `cron` service's deployments (`ops cron` failing, or the
service stopped). When it names `backup`: look at its latest deployment for `backup_failed
reason=...` (the table in "Backups and restore").

**Shutdown.** On a deploy Railway sends SIGTERM to the old deployment once the new one is
live, then SIGKILL after `RAILWAY_DEPLOYMENT_DRAINING_SECONDS` (docs.railway.com, "Deployment
Teardown"). Production sets it to 35 seconds (`deploy.drainingSeconds` on `web` in `.railway/railway.ts`;
Railway's default is 0). The app does what it can in the time it is given: it stops the worker at once (no new
job is claimed, the running conversions are cancelled so no more model calls are sent, and their
leases end now so another run requeues them immediately instead of after two minutes). Then uvicorn
takes no new connection and lets the requests under way finish for at most 25 seconds
(`GRACEFUL_SHUTDOWN_S`), so an upload that a deploy meets half way is still taken and the new deployment converts
it; one that needs longer ends in a server error and has to be sent again. The app's shutdown then
makes sure both workers are stopped (3 seconds in all) and waits for the answers to the model requests already sent, at
most until 25 seconds after the signal (`worker.ANSWERS_WAIT_S`): they are paid for, so the document's row and the day's
books get their price and the next conversion of the document gets the answers. With nothing under way the process is gone in under a
second. When these numbers change, `drainingSeconds` is raised first and lowered last. If the process is killed before the lease is
ended, the lease runs out and the job is requeued by the next worker. The requeued job starts
again on another attempt, which asks only for the pages it has no answer to (three attempts end in `lease_expired`; a worker that
shut down cleanly gives its attempt back, up to 3 times for each try). Look for
`sigterm_received`, `job_cancelled reason=shutdown`, `worker_stopped` and `answers_waited_for` (how many
requests, how many of them were `left` unanswered, and the seconds) in the logs. A conversion
runs in a child process (below): cancelling it kills the child within 0.2 seconds, so shutdown
leaves nothing running.
`tests/test_web_health.py` starts a real server, sends SIGTERM while a slow request is under way, and checks that
the request is answered and the process then exits at once.

**The conversion child.** Each conversion runs in a child process (`python -m
readablestem.web.conversion_child`, started by `web/isolated_convert.py`), so a PDF that crashes,
exhausts memory or hangs MuPDF fails that one job and the web process, its sessions and the
worker go on. The child is limited to `CONVERSION_MEMORY_MB` of address space (default 3072, plus
twice the PDF; resident memory is lower: about 0.5 GB for 6 to 30 pages, about 2 GB for a dense
100-page document) and 4 times the job's time limit in CPU seconds, and is killed at the job's time limit, when the job is deleted or taken over, and
at shutdown. Web service and child share the service's RAM: while a job converts, expect the web
process plus one child (the finished page is made by a second one after the first has ended), and if the service has a memory limit make it at least 4 GB (docs/deploy-railway.md,
"Memory, CPU and request size"). Do not set `CONVERSION_MEMORY_MB` below 1536: the table detector's ONNX runtime then
hangs instead of failing, and the job ends as `timeout`. What to look for:

| Log line or job code | Meaning |
|---|---|
| `job_failed error_code=conversion_crashed`, preceded by `conversion_child_died signal=6` (abort), `11` (segfault) or `exit_code=N` | MuPDF or another native library killed the child. That file will do it again: nothing to retry (the job page does not offer "Try again"). Keep the document id; reproduce with `readablestem convert` on a copy only if the owner agrees |
| `error_code=conversion_oom` (after `conversion_child_retry` when it was `signal=9`) | The child ran out of memory (its cap), or the kernel's OOM killer took it twice (`cgroup_oom_kills` above 0 on both `conversion_child_died` lines). Raise `CONVERSION_MEMORY_MB` only if documents that should fit are failing; a single large file is better split |
| `error_code=conversion_interrupted` (after `conversion_child_retry`; `conversion_child_died signal=9`, `15`, `1` or `2`) | The child was killed from outside twice, not by its own memory: the host was short of memory for other work (`cgroup_oom_kills` 1 on one of the two), an operator, or the host stopping it. The job page offers "Try again" and the finished steps are kept. Many at once: look at what else ran on the host then (another conversion, a deploy overlap) |
| `error_code=conversion_unavailable`, `conversion_child_unavailable` (ERROR, with `error_type` or `exit_code`), `conversion_child_check_failed` at start | The child itself cannot run (an import, a library, the table model file at `TABLE_MODEL_DIR`), not the PDF. Every job fails this way until it is fixed; the job page offers "Try again". Check the image and the volume, then redeploy |
| `error_code=conversion_unavailable` with `conversion_child_link_failed` (ERROR, `error_type`) | The child could not read a message this process sent it (`error_type` is the exception's class, for example `UnpicklingError`): the two processes disagree, which is the deployment's fault and not the PDF's. The job page offers "Try again". If it repeats, the worker and the child are running different code: redeploy |
| `conversion_child_read_failed` (WARNING, `error_type`, `errno`) | The socket to the child failed while this process was reading it. `errno=104` (connection reset) next to `conversion_child_died` is a child that ended before it had read its input; the line after it says how the job ended |
| `conversion_child_retry` | The child was killed by a SIGKILL this process did not send; the conversion was run once more. `cgroup_oom_kills` on `conversion_child_died` says whether the kernel's OOM killer did it (cgroup v2). Frequent ones mean the service is short of memory: raise its allowance, not `CONVERSION_MEMORY_MB` |
| `second_conversion_waits reason=memory` (with `free_mb`, absent when it cannot be read), later `second_conversion_resumes` | Under 5 GB was free, so a document that could have started beside the one converting waits its turn (docs/deploy-railway.md, "Memory, CPU and request size"). Nothing to do; if it is there most of the time, look at what holds the memory. Written when it changes, not at every look |
| `conversion_child_frame_refused`, then `error_code=result_too_large` | The conversion's answer was more than the web process takes: 400 MB in all (`isolated_convert.MAX_KEPT_BYTES`), 128 MB in one message, or 64 MB of JSON in one. Nearly all of an answer is pictures, and a page kept as a photograph is 4 to 8 MB of it, so this is a document with 50 or more of the largest such pages. The person is told to split it. The model calls made before are paid for |
| `conversion_child_timeout` | The converter's own backstop fired (the worker's limit normally does first: `job_timeout`, `error_code=timeout`). `conversion_child_died signal=24` is the CPU limit |
| `conversion_child_protocol` | The child sent something that is not the protocol, or did not read its answers for a minute (`what=unread`) (a bug, or a compromised child): the job is failed `conversion_crashed`. Treat repeated ones on one account as an incident |
| `conversion_child_unreaped` | A child did not die within 5 s of SIGKILL (a process stuck in the kernel); check the host |
| `page_ahead_failed` (`error_type`) | The document is done, but its student file could not be made ahead of the first view (`web/finished_page.py`: `PageFailed` is a child that ended with an error, `TimeoutExpired` one that took over 240 s, `TooMuchOutput` one that wrote more than it may). The first view makes it, in the web process: slower for that person, nothing is lost. Many at once mean the host is short of memory or processor time |
| `sample_file_not_used` | The sample document made with the image is damaged, or was made by other code or from another demo (`web/sample.py`). The app makes it itself: the first person to open it after each start waits about three seconds longer. Build the image again |
| `older_page_remade` (`seconds`) | After a release, an idle worker made a file again that an older renderer had made (docs/web.md, `Worker.remake_older`). One line for each file made; nothing to do |
| `older_facts_renewed` (`documents`, `left`) | After a release, an idle worker made what the document lists read of the finished documents again (docs/web.md, `Worker.renew_older_facts`). One line for each start that had any; `left` counts those the next view of a list sees to. Nothing to do |
| `older_facts_not_renewed` (`error_type`) | It could not do that for one document, and does not try again until the next start: the next view of a list does it, as after any release. Many at once mean this release cannot read stored results |
| `older_page_not_remade` (`error_type`) | It could not make that one, and does not try again until the next start. The first person to open the document has it made in the web process, as after any release. Many at once mean the new renderer fails on stored results: look at it before more people open theirs |
| `conversion_abandoned` | No longer expected for a hung MuPDF; it would mean a callback in the web process (the database) hung |

A crashed or out-of-memory child fails the job at once; it is not requeued, so one poison PDF
costs one attempt and not three lease expiries. `PRELOAD_TABLE_MODELS` has no effect while
conversions run in a child: each child loads what it needs (a job pays about 1.4-2 s for the child's start and
imports on the development box, more on 1 vCPU, and the table models
load in about 4-5 s on 1 vCPU; docs/web.md, "The conversion runs in a child process").

**Error pages.** Every page that fails answers in the app's plain style with a way home:
404 "Page not found", 500 "Something went wrong" (the same page whether the error was
raised or unhandled, with no document text), 503 "Not available right now". When the
database does not answer (connection refused, pool exhausted), the 503 page is a static
file, because the usual error page looks the signed-in user up in that database; it
carries `Retry-After: 30` and links to `/status`. Only the exception type is logged
(`database_unavailable`), never its message.

## Backups and restore

**What is in the database, and what a backup is for.** Documents and everything made from
them (uploads, crops, results, review edits) are deleted after `RETENTION_HOURS` (24), so
a backup mostly protects what is not temporary: accounts (the allowlist and, with open
sign-up, everyone who signed up) and admins, courses and
notation memory, the daily spend and quota counters, the content-free aggregates and usage
events, and opted-in documents (30 days). Losing the lot would cost you the allowlist
(re-add the instructors) and some history; instructors would upload again, and people who
signed themselves up would sign in again and get a new account.

An account deleted by its owner is gone from the database at once and stays in the backups
taken before, until they are dropped (the privacy notice says so for documents; the same holds
for the account row).

**What production runs.** The `backup` service (`.railway/railway.ts`): daily at 08:17 UTC it
runs `pg_dump` of the Postgres service into `/backups/readablestem-<date>.sql.gz` on its own
volume, restores that file into a scratch database `restore_check`, compares it with the live
database, drops the scratch database and logs `backup_ok file=... tables=... alembic=...`. The
command is a bash script (`set -euo pipefail`, kept readable as `backupScript` at the top of
`.railway/railway.ts` and tested by `tests/test_railway_backup_script.py`: `bash -n`, shellcheck,
and runs against stub `pg_dump` and `psql`). The dump is written to a `.part` file and moved into
place only after every check has passed: `gzip -t` reads it back, it ends with pg_dump's
`-- PostgreSQL database dump complete` line (a dump cut short does not), it restores with
`ON_ERROR_STOP`, every public table of the live database exists in the restore and
`alembic_version` matches. Any failure removes the `.part` file, prints `backup_failed
reason=...` and exits 1, so the run shows as failed and the heartbeat stays old. Reasons: `dump`,
`gzip_test`, `dump_read`, `dump_incomplete`, `restore_prepare`, `restore`, `read_live`,
`read_restore`, `no_tables`, `missing_tables`, `alembic_mismatch`, `restore_cleanup`, `move`,
`heartbeat` (the dump was kept but `ops_heartbeat` could not be written, usually because the
migration that makes the table has not run). Only after a good run does it upsert the `backup`
heartbeat. Every run, a failed one too, ends by deleting dumps older than 5 days (and `.part`
leftovers older than a day), so the last 6 are kept; the newest good dump always stays, so while
backups keep failing that one can be older. There is no
point-in-time recovery and Railway's own scheduled volume backups are not used (they need a Pro
workspace). That is deliberate: every dump holds the documents present when it ran, so keeping
more would stretch "deleted after 24 hours" past the "about a week" the privacy page promises
(deploy-railway.md, "As deployed"). The cost is a restore point up to a day old. If you want more,
change the privacy page first.

**Check it** when `/healthz/ops` names `backup`, and now and then by hand: open the `backup`
service's latest deployment in Railway and look for a `backup_ok` line from today, with `tables=`
and `alembic=` as expected (`ls -l /backups` at the end of the log lists the dumps kept). A run
that failed shows in the deployments list and as `backup_failed reason=...`.

**Restoring for real** (drill: not yet done; write the date and the minutes it took here when
it is). Restore into a new database on the same server, never over the live one. Inside the
`backup` service `$PGURL` *is* the live database: never pipe a dump into it.

1. **Stop every writer.** Scale `web` and `cron` to 0 replicas (each service's Settings, Replicas,
   or `railway scale --service web <region>=0`, the region as `.railway/railway.ts` names it).
   Otherwise the worker and the purge keep writing to the old database while you restore.
2. **Make the empty database.** `railway ssh --service backup`, then
   `psql "$PGURL" -c "CREATE DATABASE restored"`. The volume then holds two copies, as during the
   daily check; the storage cap (`STORAGE_GLOBAL_MAX_MB`, 40% of the volume) leaves room for it.
3. **Restore the dump into it.** Still in the `backup` service:
   `restored=$(echo "$PGURL" | sed 's#/[^/?]*\([?].*\)\{0,1\}$#/restored\1#')` (the live URL with
   the database name changed, as the backup script's `db_url` does), then
   `gunzip -c /backups/readablestem-<date>.sql.gz | psql -v ON_ERROR_STOP=1 "$restored"`. It takes
   about as long as the restore in the daily check. Any error: drop `restored` and start again.
4. **Erase again the accounts erased after the dump.** From a machine with the repository, through
   the Postgres service's public TCP proxy (add it for this, remove it afterwards):
   `DATABASE_URL=<proxy URL, database restored> uv run readablestem ops replay-erasures`, with
   `--ledger-csv ledger.csv` when the old database could be read (export its ledger first; next
   paragraphs).
5. **Check the copy.** `DATABASE_URL=<the same URL> uv run readablestem ops backup-check`: it
   exits 1 unless the schema is at the migration head, every table exists and an admin can sign
   in.
6. **Switch and start again.** Set `DATABASE_URL` on `web` and `cron`, and `PGURL` on `backup`,
   to the internal URL with the database `restored` (the variables are preserved by
   `.railway/railway.ts`, so a deploy keeps them). Scale `web` and `cron` back to 1 and run the
   cron once (`railway cron`): the restore brought back documents that retention had already
   deleted, and the purge removes them again. Sign in. Drop the old database once the restored
   one has served a day; until then it still holds the documents it had.

**Accounts erased after the backup come back with it.** Erasing an account (the Account page,
`readablestem users delete`) writes a row to `erasure_ledger`: a SHA-256 of the user id and the
time, nothing that says who it was, kept for ever. The backup has the ledger as it was when it
ran, so its newer entries are missing. To erase the people who asked after the backup was made:

1. **If the current database can still be reached**, before restoring, export its ledger:
   `psql "$OLD_DATABASE_URL" -c "\copy erasure_ledger to 'ledger.csv' csv header"`.
2. Restore the dump (above, steps 1 to 3).
3. Replay, against the restored database (step 4):
   `DATABASE_URL=... uv run readablestem ops replay-erasures --ledger-csv ledger.csv`
   (leave the option out when there is no export). It merges the file into the ledger, then erases
   every account whose hashed id is in it, with the same code as a deletion request, and prints
   `ledger_imported=N accounts_erased=M`. Running it twice does nothing the second time; it never
   touches an account the ledger does not name.

What this does not cover: if the database is lost entirely and the newest dump is the only copy,
the ledger entries written after that dump are gone with it, and the people who erased their
accounts in that window (up to a day, plus whatever the last good dump missed) are back with
their accounts, though not their documents (those expire after 24 hours anyway). Nothing in this
repository can know about them; if you have a record of such requests (email), run
`readablestem users delete EMAIL --yes` for each. Sign-in identities, courses and notation memory
return with the account until you do. Usage events, accounts and all other rows of the person
are removed by the replay in full, as by a normal deletion.

`backup-check` reads the copy and prints table names and row counts only. It exits 1 unless
the schema is at this release's migration head (`schema=head`; `ahead` means a newer
release migrated it, fine for a rollback), every table exists, and at least one admin can
sign in. It also prints the age of the newest job and the newest spend day, which should
match the day the backup was taken.

**Any Postgres: the pg_dump drill.** `readablestem ops restore-drill` takes the database in
`DATABASE_URL`, runs `pg_dump` (custom format) into a private temporary directory, runs
`pg_restore` into a scratch database on the same server, runs the same checks as
`backup-check` on the scratch copy, compares the row counts with the source and drops the
scratch database and the dump file whatever happens. It needs the PostgreSQL client tools
on the machine (`--pg-bin DIR` if they are not on PATH) and a user allowed to create
databases (the Postgres service's own user on Railway, reached through its public TCP proxy,
which you remove afterwards). The output is counts only. The `backup` service does the same
by shell commands every day. `tests/test_ops_backup.py` runs both commands against a real
Postgres.

## Open sign-up (`SIGNUP_MODE=open`)

What to look at, and what to do. Setting and design: docs/web.md, "Sign-up modes and access
tiers".

- **The Admin page** shows "New accounts today (UTC)" against `MAX_NEW_ACCOUNTS_PER_DAY`,
  accounts by tier and blocked, the open pool's spend, and every account with its tier. A day
  that fills the account count early, or the pool by mid-morning, is the thing to notice; the
  public `/status` page says when conversions are paused (it does not distinguish the pool).
- **The day's cap.** The first time in a UTC day that `MAX_NEW_ACCOUNTS_PER_DAY` turns someone
  away the app logs `signup_cap_reached` (a WARNING with `code=daily_cap`, nothing about the
  person), once per day however many sign-ins are refused (`signup_days.cap_warned`), and the Admin
  page shows a notice above the sign-up numbers until midnight UTC. Nothing mails you: look at the
  Admin page, or search the logs for `signup_cap_reached`.
- **Spend by person.** The Admin page lists the 20 biggest spenders today, and over all days kept,
  by the same pseudonym as the usage tables (`u-` and the start of the user id), never next to an
  email. The figure is `quota_days.spent_usd`, added when a model call settles, for the person who
  owns the job (conversions and reads from review; a hold that was given back and settled late
  still counts). It lives and dies with the person's `quota_days` rows (deleted when they are
  erased). To see who a pseudonym is, match the id prefix in the database. The global daily total
  stays in `spend_days`; spend recorded before this release has no person.
- **Logs.** `signup` (one per new account, provider only), `login_refused` with `reason` =
  `blocked`, `signups_full` or `not_allowlisted`, `rate_limited` with `rule=signup`,
  `upload_rejected` with `code=open_pool`, `reread_refused` with `scope=allowance` and
  `account_deleted`. No address or name in any of them.
- **Block someone** on the Admin page ("Block" next to an open-tier account, "Remove" next to an
  invited one) or with `readablestem users deny EMAIL`. They are signed out everywhere, their
  queued and running jobs are stopped with `access_removed`, and sign-ins are refused without
  making a new account. `readablestem users unblock EMAIL` or the Unblock button lets them back
  with the tier they had.
- **Stop new accounts now** by setting `MAX_NEW_ACCOUNTS_PER_DAY=0` (people who already have an
  account carry on) and redeploying or restarting. `SIGNUP_MODE=allowlist` does the same and
  more: nobody new can sign in at all. Neither signs anyone out.
- **Pause strangers' spending** by setting `OPEN_TIER_DAILY_SPEND_CAP_USD=0`: their uploads are
  refused, their queued jobs wait, invited people are unaffected.
- **Deletion requests.** A person can delete their own account (Account page). If they cannot sign
  in, `readablestem users delete EMAIL --yes` does the same. Backups keep the row until they roll
  over.
- **A day's accounts are counted once.** Deleting an account does not give its place back, and an
  address that deleted its account today comes back with the day's pages, reads and place already
  used (`deleted_accounts`, a keyed hash of the address, purged the next day). The per-address rule
  (5 an hour) and the pool bound what a determined person can still do with many addresses.
- **Spend holds.** `holds_released` (a warning, with a count and dollars) means a dead process's
  holds were given back, at start-up, by the hourly backstop or when a lease ran out; one after a
  deploy is normal. Holds are rows of `spend_holds`; a row older than a day with the worker running
  is a bug.

## Sandbox probe

The probe prints `backend=bwrap` or `backend=landlock`: bubblewrap when it can start, else the
Landlock backend (docs/security.md, "Landlock backend"). Where a platform forbids user
namespaces (Railway does) `bwrap=ok` can still come with `backend=landlock`: that is the
expected answer there, and PASS means the Landlock checks held. `READABLESTEM_SANDBOX_BACKEND=bwrap`
or `landlock` in the environment of `ops sandbox-probe` (or of the test run) tries only that one.

**At start-up.** There is no shell on Railway to run the probe by hand, so the web process runs it
itself, in the background, when it starts and LaTeXML is in the image
(`web/sandbox_status.py`; `SANDBOX_PROBE_AT_STARTUP`, default on, `SANDBOX_PROBE_TIMEOUT_S`, default
240). It is the same probe with `--require-latexml`. It logs one line, `sandbox_probe result=PASS|FAIL
<check>=<value> ...` (the probe's own check names and one-word answers, nothing else), and
`/admin/health` (admin only) shows it under `sandbox`: `state` (`running`, `pass`, `fail`, `timeout`,
`not_installed` or `not_run`), `result`, `checks`, `bound_mb`, `cgroup`, `seccomp`, `checked_at`.
Neither start-up nor `/healthz` waits for it. In production (2026-11-04) the probe reports PASS on the Landlock backend, and
`FEATURE_LATEX_SOURCE` is on. If it ever fails, the step codes (`landlock_step=`, docs/security.md,
"Why it did not start") say why. `FEATURE_LATEX_SOURCE` takes effect only while the state is `pass`. While the
probe runs the pages offer LaTeX, and such an upload waits for the answer, at most 30 s
(`routes.jobs.PROBE_WAIT_S`), before it takes one of the `MAX_CONCURRENT_UPLOADS` places, so other uploads are
checked meanwhile. After a longer wait, a FAIL or a timeout it gets the 503 "LaTeX source is not available on
this server right now" answer, and after a FAIL or a timeout the pages do not offer it. A redeploy runs the
probe again.

`readablestem ops sandbox-probe` says whether the sandbox for uploaded TeX (`core/sandbox.py`,
docs/security.md, "Running uploaded TeX") works on the machine it runs on. Platforms may forbid the
unprivileged user namespaces bubblewrap needs, so run it on the deployed image, not on a laptop:

```
railway ssh -s web -- readablestem ops sandbox-probe            # name=value lines, then PASS or FAIL
railway ssh -s web -- readablestem ops sandbox-probe --require-latexml
```

Exit status 0 is PASS, 1 is FAIL. The checks, one line each: `bwrap`, `prlimit`, `sandbox_start`;
inside the sandbox `sandbox_env` (empty environment), `sandbox_no_secrets` (a variable set in the
probe's own environment is absent), `sandbox_no_etc` (no `/etc/passwd`, `/app`, `/home`),
`sandbox_pid1_environ` (empty), `sandbox_no_network`, `sandbox_output_writable`,
`sandbox_root_readonly`; the caps `sandbox_memory_cap`, `sandbox_wall_cap`, `sandbox_output_cap`,
`sandbox_task_cap`, `sandbox_file_cap`; `sandbox_total_bound_mb` (the cgroup's memory limit, else tasks x address space of `source.latexml.LIMITS`: 2048) and `sandbox_total_bound` (`fail` when it is over `SOURCE_SANDBOX_MAX_TOTAL_MB`, which fails the probe with `--require-latexml`); `sandbox_seccomp` (the filter denies `ptrace` inside;
`unsupported` on a machine other than x86-64 and arm64, which does not fail the probe);
and `latexml` (`ok` with `latexml_seconds`, or `missing` when the image was built without
LaTeXML; `--require-latexml` turns `missing` into a failure). Then a child started the way every
child that parses uploads is (`sandbox.confined`; docs/security.md, "Uploads and abuse limits"):
`parser_child` (`landlock`, or `unconfined` where Landlock or seccomp is missing),
`pid1_environ_readable` (`fail` when the child can read `/proc/1/environ` or the probe's own
environ, else `no`) and `parser_child_inet_socket` (`fail` when it can open an INET socket);
`parser_child_start=fail` when the child did not start. Information lines that never fail
the probe: `sandbox_cgroup` (`ok` when the container delegates a cgroup v2, so memory and tasks are also capped for the whole group; `unavailable`: the memory cap is then per process), `seccomp_mode`, `landlock_abi`, whether a same-UID process can read another's
`/proc/<pid>/environ` with and without `PR_SET_DUMPABLE=0`, and `fallback_unshare_net` (whether a
plain child could cut its own network; it would still see every file, so it is not used). If it
fails, keep `FEATURE_LATEX_SOURCE` off; the alternative is a separate service with no secrets.
Nothing it prints is document content.

## When something goes wrong

| Symptom | Look at | Usual fix |
|---|---|---|
| The GitHub uptime `/readyz` run failed, or a Railway deploy or crash notification | `@severity:WARNING` logs; the web service's deployments list | Roll back to the last good deployment (deploy-railway.md, "Ship a new version") |
| `/healthz` answers 503, or `/readyz` shows `database: unreachable` | The database: the Postgres service's state and connections. Users meanwhile see a calm "Not available right now" page (503 with `Retry-After`) | See "Too many connections" below |
| `/readyz` shows `worker: stalled` or `stopped`, or documents wait for ever (`/status` says "Conversions are paused") | `worker_stalled_exit` (CRITICAL), `worker_loop_error`, `lease_refresh_failed` and `conversion_abandoned` in the logs (a hung MuPDF no longer stalls the worker: its child is killed at the time limit) | The worker thread is stuck or dead; documents are queued but nothing converts. After 6 minutes with no sign of life the process exits by itself (`worker_stalled_exit`) and Railway's restart policy starts a new one; the running job's lease expires and it is requeued. If it keeps happening, or the process does not come back, redeploy the web service (`railway up --service web`, or Redeploy on its latest deployment) and look for the call that hangs (a database that stopped answering: `connect_timeout`, `lock_timeout`) |
| `/readyz` shows `model_provider: no_key` or `unpriced_model` | `ANTHROPIC_API_KEY` is set on the web service; `ANTHROPIC_MAIN_MODEL` names a model in `models/pricing.py` | Set the variable and redeploy, or fix the model name |
| Conversions fail with `reason:budget_daily`, jobs end `error:budget_daily`, or `claims_paused` in the logs | Spend today vs `DAILY_SPEND_CAP_USD` | Working as designed: users see a "Stopped early" note or "Waiting until 00:00 UTC", and queued jobs start after 00:00 UTC. Raise the cap only on purpose |
| Conversions fail with provider errors | `call:<model>:outcome:api_error` counts; OpenAI or Anthropic dashboard | The OpenAI project limit may be reached (HTTP 429 `project_spend_limit_exceeded`); with Claude, the workspace limit or rate limit (HTTP 429 `rate_limit_error`), or a key not scoped to a workspace (HTTP 400, set `ANTHROPIC_WORKSPACE_ID`) |
| The `cron` service's run failed, or `purge_backstop_deleted` in the web logs | The `cron` service's deployments list and logs; `@message:purge_backstop_deleted OR @message:aggregate_failed` | The worker's backstop keeps purging meanwhile, so documents are still deleted on time; fix the cron anyway. `aggregate_failed` (with `error_type` and `stack`): the purge still ran, so fix the bug; jobs stay unaggregated until then. A job that expires first is aggregated as it is deleted, or, if that fails too (`aggregate_on_delete_failed`), counted in `unaggregated_deleted` |
| `/healthz/ops` is 503 naming `backup`, or no `backup_ok` line today | The `backup` service's latest deployment log: `backup_failed reason=...` ("Backups and restore") | Read the reason (a full `/backups` volume, a database that cannot be reached, a dump that was cut short or did not restore, a missing table). The previous good dump is kept until it ages out; fix it before then |
| `/healthz/ops` is 503 naming `cron` | The `cron` service's latest deployment and logs | `ops cron` is failing (`aggregate_failed`, a database error) or the service has stopped; fix it and redeploy the service, or run `readablestem ops cron` once by hand |
| `/healthz/ops` is 503 naming `queue` | `/admin`: "Oldest waiting document"; `/readyz`'s `worker` word; `job_claimed` lines in the logs | A document that could start has waited over 30 minutes. With `worker: stalled` or `stopped`, see the `/readyz` row above. With `ok` and no `job_claimed` lines, the claim query finds nothing it may take (the owner is off the allowlist, say). With many documents claimed, the queue is only long. Two convert at once, unless little is left of the day's, the pool's or the person's money, both are over 20 pages, under 5 GB of memory is free (`second_conversion_waits`) or `CONVERSIONS_AT_ONCE=1` (docs/web.md, "Worker"): `beside` in `job_claimed` is how many were converting |
| `/healthz/ops` is 503 naming `failures` | `/admin`: "Stopped on our side, last hour"; `@message:job_failed` with their `error_code` | More than 3 documents stopped on our side in an hour. Read the codes in the rows of "The conversion child" and above (`conversion_interrupted` many at once: the host is short of memory; `conversion_unavailable`: the image; `store_failed`: the database). Each of those documents offers "Try again" |
| The GitHub "Uptime" workflow stopped running, or its last run is over 60 days old, or its ops job fails with "no commit for N days" | The Actions tab: a "disabled" banner | GitHub turns off scheduled workflows in a public repository after 60 days with no commit; the ops job fails from day 51 to warn first. Push a commit (any small fix), or press "Enable workflow" once it is off |
| `unaggregated_deleted` above 0 | The cron history | Some statistics are lost for those jobs; nothing else to do |
| Purge itself failing | `purge_done` missing for over an hour (from both `source=cron` and `source=worker`), or `purge_backstop_failed` | Treat as a privacy incident: run `readablestem ops purge` by hand, then fix the cause. Job pages already answer 404 once `retain_until` has passed, purged or not |
| Too many connections | The Postgres service's connection count (`max_connections`, `SHOW max_connections`) | The web process pools up to 10 connections (5 plus 5 overflow; the routes are synchronous, so each request in a query holds one, and never two, and one that draws a document holds none for the drawing) and the cron service opens its own for a few seconds an hour, the backup's `psql` a few more once a day; Railway's Postgres allows 100 by default (`max_connections`), so one web replica uses a tenth. Two replicas would still fit, but the rate limits and the upload gate are per process |
| The GitHub uptime run failed | The run's log (`/readyz` job or `/healthz/ops` job) | For `/readyz`: the rows above and the custom domain and certificate. For `/healthz/ops`: the rows above for `backup`, `cron`, `queue` and `failures` (`/admin` names which), and the commit-age step |

## CI and dependency updates

`ci.yml` runs on every push to `main` and every pull request. On `main` it skips what the merged
pull request already passed on the same tree ([development.md](development.md), "CI"):

| Job | What it checks |
|---|---|
| `tested` | On a push to `main`, whether the merged pull request's run passed on exactly this tree. If so, only `static` on 3.14 runs; if it cannot tell, everything runs |
| `static` (3.12, 3.14) | `ruff check`, `ruff format --check`, `ty check src`, `scripts/dead_code.py` (no function, class, method or property of the package without a caller in `src` or `scripts`; tests do not count), a compile of every Python file and an import of every module |
| `pytest` (shards) | `pytest -n logical --shard i/6` on Python 3.12, the version production runs (offline, parallel; Postgres tests use the embedded server). Python 3.14 gets the `static` checks only. Rules and sharding: [development.md](development.md), "CI" |
| `ci-passed` | Fails if any other job failed, was cancelled, or was skipped without `tested` saying so; also if a collected test ran in no shard or in two, or a route of the app gave no test its own answer (only refusals); the one check to require in branch protection |
| `postgres` | `alembic upgrade head` and `alembic check` (models match migrations), then `pytest -m postgres`, against a Postgres 18 service container (the major the backup image uses). Zero collected tests fails the job |
| `browser` | `pytest -m browser -n 3 --dist loadfile --shard i/4` (four jobs) with Playwright Chromium (axe-core checks); the browsers and axe-core are cached; zero collected tests fails the job |
| `dependency-audit` | `pip-audit` over the exported lock (all groups and extras); any known vulnerability fails the job. An unfixable one needs a commented ignore entry in the workflow |
| `CodeQL` (own workflow) | CodeQL for Python and GitHub Actions on push to main and weekly |
| `docker` | Builds the image production deploys (no push; `INSTALL_LATEXML=true`, as on Railway) and checks the entry point, the non-root user, LaTeXML and ImageMagick's locked-down policy |
| `eval-gate` | When a change touches the package: `readablestem eval burden --against data/eval/burden-corpus.json --same`, a replay of the corpus from its recorded answers, in two shards that each replay half of the files (`scripts/eval_gate_shard.py`). Fails when a page says something else, or an upload asks for other decisions, than the committed record has (docs/eval.md, "The replay record, and CI"). The tasks that call a model are measured by hand |
| `secret-scan` | gitleaks over the full history |

Every action is pinned to a commit SHA with its tag in a comment; Dependabot proposes
updates monthly. `eval-guard.yml` fails a pull request that changes a model constant or a
prompt without the matching `data/eval/latest-*.json` (label `eval-unchanged` or trailer
`Eval-Unchanged: <reason>` to opt out). See `docs/eval.md`, "Eval guard".
