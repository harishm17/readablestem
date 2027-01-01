# Security

What the service protects, the rules that protect it, and the risks that are accepted. Read it before
you add a route, a parser, a setting that sends something, or a program that opens an upload. To
report a problem, see [SECURITY.md](../SECURITY.md).

## What is protected, and from whom

The assets are the course documents people upload and what is made from them, the names and email
addresses of people with an account, the session cookie, the model provider's key and the money it can
spend, and the database.

| Who or what | What it can try | What answers it |
|---|---|---|
| Anyone on the internet | Public pages, sign-in, floods | Sign-in, CSRF tokens, rate limits, body limits, headers |
| Someone making many accounts | The free allowance again and again | Verified addresses, a daily cap on new accounts, a separate pool of money for them |
| A signed-in person | Other people's ids, hostile files | One access check for each document, the same 404 for everything that is not theirs, quotas |
| A crafted file | Crash the parser, fill memory, run code, smuggle markup or instructions | Confined child processes with limits, budgets, escaping |
| The model's answer | Markup, unsafe addresses, wrong content | Validation, then HTML built by escaping and from allowlists |
| A stolen cookie or an old copy of one | Use somebody's account | Signed cookies tied to a session version that sign-out raises |

Not defended against: a distributed flood (the host's job), whoever controls the hosting or the
provider account, and what the provider does with what it is sent ("Where document data goes").

## Sign-in and sessions

- Google and Microsoft sign-in go through Authlib (`web/auth.py`, `web/microsoft.py`). Only an address
  the provider verified is trusted. A Microsoft account must come from a directory in
  `MS_ALLOWED_TENANTS`, and its address counts only when that directory verified it.
- An address that has signed in with one Google account is refused with another
  (`login_refused reason=subject_mismatch`): an address can be given to somebody new. How to undo it:
  [operations.md](operations.md), "Accounts and support".
- `users.is_allowed` is read on **every request**, so removing or blocking a person ends their session
  at once. The same holds for an admin who is no longer one.
- The cookie is signed and not encrypted: its owner can read it. It holds the user's id, the session
  version, the secret behind the CSRF tokens and one-time notices. Never put document text, an address
  or a file name in a notice. It is HttpOnly and SameSite=Lax, lasts 7 days, and in production is
  Secure with the `__Host-` prefix. Signing in makes a new one; signing out raises
  `users.session_version`, which ends every copy.
- The development sign-in needs `ENV` to be `dev` or `test` and `DEV_LOGIN_ENABLED`. Production refuses
  to start with it on.

**CSRF.** Every route that changes something is a POST that checks the session's token in the form body
(`deps.require_csrf`). The upload checks it after the file has streamed in. A token is printed under a
new random mask in each answer, because pages are compressed and the size of a compressed page could
otherwise give it away (BREACH). A GET changes nothing the owner would notice; the one exception is that
the owner's download restarts the document's deletion clock.

## Who may call what

`ROUTES` in `tests/test_audit_authz.py` classes every route as public, signed-in, signed address or
admin, and the test fails for a route that is not in it. It then calls each one as a stranger, as an
admin and signed out.

- Everything under a document goes through `job_access(session, job_id, user, need)`, where
  `need` is `view`, `review` or `owner`. A course goes through `notation.owned_course`.
- A stranger gets the **same** 404 as for an id that was never used, so ids cannot be probed.
- An admin has no access to anybody's documents. Support works from ids and counts.
- A document past its deletion time is refused to everybody, before any share is read, whether or not
  the purge has run.

### Sharing a document with named people

The owner can give a person the right to view or review one document (`web/shares.py`, at most 10 people
a document). There is no link that works without signing in, and nothing is emailed.

- The person must be signed in with exactly that address, and the sign-in must have **proved** it
  (`CurrentUser.email_verified`). Microsoft's sign-in name and an address an admin linked do not count.
  A person whose own address was named but not proved is asked to sign in again; anyone else gets the 404.
- `view` gives the finished page, the downloads and the review record, and never a draft. `review` adds the
  review screen, its decisions and its edits. Everything else (delete, retry, settings, a revised version,
  combining, sharing) is the owner's.
- A share is read from the database on every request, so removing it works on the next click.
- Nobody undoes another person's review decision.
- A model read a reviewer asks for uses the owner's money, daily count and rate limit, so sharing never
  raises what a document can spend. Only the owner's own actions keep the document longer.
- Only the owner sees email addresses. Logs carry ids, the right and a category, never an address.

**Course grants** (`FEATURE_COURSE_GRANTS`) give the same two rights to every document of a course, now
and later. `shares.role_of` is the only function that reads either kind of right. A grant counts only when
the course belongs to the document's owner and the address was proved. A person who reaches a document
only through a course and did not prove their address gets the plain 404, so membership is not revealed.
With the setting off, a stored grant gives nothing. What must be done before it is turned on:
[deploy-railway.md](deploy-railway.md), "Before FEATURE_COURSE_GRANTS is turned on".

## Headers and the converted document

`web/security.py` sets the headers of every answer, error pages included. The app's own pages allow
scripts and styles from this site only, with no inline script. The one inline `<style>`, the marks on the
review screen, is allowed by its hash and holds only numbers and checked element ids. Pages of a signed-in
person are `no-store`; only an answer marked `Cache-Control: public` may be kept in memory compressed.

The converted document is served under `sandbox; default-src 'none'`: even hostile markup could not run a
script, send a form or read a cookie. A downloaded copy has no such header, so the file is also built to
be inert: no script, no event handler, nothing loaded from outside.

**Pictures with an address of their own** (`web/view_pictures.py`). `/view` gives the large pictures of a
long document their own addresses so that the words arrive first. A sandboxed page sends no cookie, so the
address carries a signed right: who asked, for which document, for 10 minutes. The right only says who is
asking. Each request asks the database again, so a deletion, a share taken back, a block or a sign-out ends
it at once. Someone who is handed such an address can see that one picture until then. Every refusal is the
same empty 404.

## Uploads and abuse limits

The values marked with a setting's name are in `config.py`, and the rate limits in `RULES` of
`web/abuse.py`.

| Limit | Value | Where |
|---|---|---|
| Body of any request but an upload | 1 MiB, cut off while it streams | `web/security.py` |
| Upload | `MAX_UPLOAD_MB` and `MAX_PAGES_PER_JOB` to convert at once; `MAX_LARGE_UPLOAD_MB` and `MAX_SOURCE_PAGES` for a file kept while its pages are chosen, 2 a person | `web/uploads.py`, `web/pending.py` |
| Uploads in progress | 1 a person, 3 of the largest an instance; a body that brings nothing for 30 s is ended | `UploadGate` |
| Uploads arriving in pieces | 1 a person, 2 of the largest an instance, in memory; dropped 10 minutes after the last new piece and 2 hours after the first; when they are full, uploads go the ordinary way | `web/pieces.py` |
| Files in one upload, and documents waiting or converting | 30, or 10 for an account made by open sign-up | `web/access.py` |
| Kept documents | 40 a person | `web/intake.py` |
| Stored bytes | `STORAGE_PER_USER_MB`, `STORAGE_OPEN_TIER_MB`, `STORAGE_GLOBAL_MAX_MB` | `web/storage.py` |
| Pages a day | `PER_USER_DAILY_PAGE_QUOTA`, `OPEN_TIER_DAILY_PAGE_QUOTA` | `web/quota.py` |
| New accounts | `MAX_NEW_ACCOUNTS_PER_DAY`, and 5 an hour from one address | `web/quota.py`, `web/abuse.py` |
| Money | `DAILY_SPEND_CAP_USD`, the open tier's pool and share, and caps for each document | `web/spend.py`, `web/worker.py` |
| Tries again of one document | 3 | `web/states.py` |
| Zips of several documents | 15 in 10 minutes; each is made and sent one document at a time | `web/abuse.py`, `web/bundle.py` |

A limit on what is stored or counted is checked in the transaction that uses it, with the person's row
locked, so two requests cannot both pass. Deleting an account does not reset the day: a keyed hash of the
address keeps the day's pages and place until the next day (`web/tombstones.py`).

The rate limits are in memory, for each instance, and a restart forgets them. Production refuses to start
without them. They need the caller's address, which is the entry `TRUSTED_PROXY_HOPS` places from the right
of `X-Forwarded-For`; anything further left was written by the client. **If the number is wrong, the limits
are shared by everyone or by no one.** The log line `proxy_hops_unexpected` is the only live check.

## Files from outside

### Every parser runs in a confined child

MuPDF, LibreOffice, LaTeXML and pandoc read bytes from the internet, so none of them runs in the web
process on an upload. Each question about a file gets a process of its own that is never used for a second
file: the upload checks and page pictures (`web/pdf_probe.py`), the conversion
(`web/isolated_convert.py`, `web/conversion_child.py`), the finished page (`web/finished_page.py`) and the
Office converter (`web/office_convert.py`).

Start every such child through `sandbox.confined` (`core/sandbox.py`). An empty environment is not
enough: the child has the web process's user, so it could read the keys from `/proc`. Under it the child
reads the system's folders and its own program, writes one private folder, opens no network socket and
cannot act on a process outside its own. Limits on memory, CPU, time and output come on top. A machine
without Landlock or seccomp starts these children unconfined, and `ops sandbox-probe` then fails.

The conversion child has no key, no database address and no token. It asks the parent for model requests
over a socket, and the parent checks each one: only configured models, only the steps' own answer formats,
bounded sizes, all under the document's spend caps. The parent reads JSON and bytes and never unpickles
what a child sent. One message holds at most 64 MB of JSON and 1 million lists and objects (`MAX_JSON_BYTES`,
`MAX_JSON_CONTAINERS`), counted before it is read, and its check ends at the first wrong item of a list
(`core/untrusted.py`). Validate what a child sent with that module, not with `model_validate`. So a file
that takes over its child can spend that document's allowance and spoil that document's result. It cannot leave a false answer for a later document: the web process keeps the model's
own answer, under a key it works out itself from the request it sent (`isolated_convert._hold_answer`), and the
child says only which question's answer to keep or to drop.

### Structure trees and links

MuPDF does work for every page of a file whose catalog names a structure tree, inside calls that cannot be
stopped, and tiny files made that cost many seconds a page. So **MuPDF never runs a page of a file whose
catalog has a `/StructTreeRoot`**. `structure_move.move` puts the tree under a private key, the upload
stores those bytes, and our own reader (`pipeline/pdf_pages/stated.py`) reads it with bounded work. No key in a
file is trusted to say that this was done: the server keeps the digest of the bytes it moved, and any other
bytes are moved again before a page is run. New code that opens a PDF gets its bytes from
`structure_move.for_pages`.

A page with more than 5,000 annotations, or a document with more than 50,000, is refused
(`too_many_links`).

### Content budget

A small file can inflate to hundreds of megabytes of drawing instructions, and every step that reads the
page parses them again. `core/content_budget.py` counts how far the content inflates before anything parses
it, and stops at 32 MiB for a page and 128 MiB for a document (`content_too_large`). The budget is checked at
the upload and again by the conversion. Raising it needs a plan for memory: a real paper just above it took
over a gigabyte in the conversion and as much again beside it.

A form drawn many times and a damaged file that MuPDF rebuilds are not covered by the budget. The child's
time limit (30 s at the upload) and memory cap stop those.

### Pixel budget

A few hundred bytes can hold a picture of 20,000 by 20,000 pixels. Open images only through
`core.images.open_within_budget`, which reads the size first and refuses more than 40 million pixels. The
upload refuses a PDF that holds a picture of more than 100 million, and one document may take 30 s of
decoding (`image_too_large`).

### Word and PowerPoint files

`web/office_convert.py` checks the zip before LibreOffice sees it: number and size of entries, no
macros, no encryption, no document type declarations, and no reference outside the file except an ordinary
link, because LibreOffice fetches a linked picture while it converts. LibreOffice then runs with macros off
and no usable network, in a private folder that is removed afterwards. Only the PDF it makes is stored, and
it is checked like any upload.

## Running uploaded TeX

A `.tex` file is a program. With `FEATURE_LATEX_SOURCE` on, LaTeXML runs it only inside
`sandbox.run`, which uses bubblewrap where the platform allows user namespaces and Landlock with seccomp
where it does not (Railway). **There is no unsandboxed fallback.** Where neither works the run is refused.
The web process runs the sandbox probe at start, and LaTeX files are refused with a 503 until it has passed
(`web/sandbox_status.py`). A Word file read from the file itself (`FEATURE_WORD_SOURCE`) runs pandoc in the
same sandbox, on a rebuilt copy of the file.

| Layer | Stops | Don't rely on it for |
|---|---|---|
| Zip rules (`web/archive_intake.py`) | Bombs, paths and links that leave the folder, unlisted file kinds | What is in a `.tex` file |
| Lint (`source/lint.py`) | The plain forms of `\write18`, `\openout` and outside paths | Security: TeX can rebuild any command |
| The conversion child | Keys and the database address, which it does not have | TeX, which runs below it |
| The sandbox | Files outside the job, programs, the network, endless runs, too much memory or disk | A kernel flaw |

The limits are in `source/latexml.py` and `source/pandoc.py`. LaTeXML gets 120 s, 200 MB of output a run
(two runs at most for one job) and 4 tasks of 512 MB each, so at most 2 GB, and `SOURCE_SANDBOX_MAX_TOTAL_MB`
must cover that.
`sandbox.exclusive` lets one source conversion run at a time on the machine; without it the bound would
not hold.

### Landlock backend

Without namespaces the program has the same user and sees the same process numbers as the web app.
`core/landlock_exec.py` starts a supervisor, which starts the program with these layers:

- **Files:** Landlock lets it read the system's folders and the job's input, and write the job's output and
  a scratch folder. It reads nothing in `/proc`, `/app`, `/home` or `/tmp`. Landlock ABI 6 or later is
  required, because that version also stops signals to other processes.
- **System calls:** seccomp (`core/seccomp.py`) refuses sockets, every call that names another process,
  memory that the limits do not count, changes to file metadata, and leaving the process group.
- **Tasks and memory:** the kernel's task limit counts every task of the user, so it is worked out at
  start and a supervisor checks the program's own tasks every 0.05 s. The group is ended when it holds more
  than 768 MB.
- **Keys:** the web process and the conversion child make themselves unreadable to others of the same user
  (`sandbox.make_undumpable`).

LaTeXML must start no other process. Perl waits five seconds for each process it is refused, so
`source/latexml.py` keeps it from looking for any. pandoc needs its threads, which is why a Word file
read directly is converted with no other document beside it. A LaTeX file may run beside one PDF (on
fewer than four processors only a short one, `web/fair_queue.py`), and never beside another LaTeX file.

When the backend cannot start, the launcher reports a fixed code for the step that failed, such as
`landlock_restrict_self` or `prlimit_nproc`, with the name of the error. `abi_below_min` means the kernel is
too old. The codes are the arguments of `fail` in `core/landlock_exec.py`. Nothing the program prints can
set one. `ops sandbox-probe` prints it as `landlock_step=`, and `can_<call>=` says which calls the container
allows. How to run the probe: [operations.md](operations.md), "Sandbox probe".

What this backend leaves open:

- The program can have the system's loader run a file it wrote. That code is held by the same rules, but it
  can touch memory fast, up to the 2 GB, before the check every 0.1 s sees it. Disk is bounded by the same
  check.
- For up to 0.05 s it can have more tasks than allowed.
- The list of refused calls is a deny-list. A call that a later kernel adds is allowed until it is listed.
- It can see that a file exists, with its size and owner, but not read it.

`tests/test_source_escapes.py` runs hostile TeX through both backends with the lint off.

## Output escaping

Jinja's autoescape is on for every template. Everything from a model or a document that reaches the
converted file is escaped or rebuilt from a parsed tree: MathML from an allowlist (`web/mathml.py`), link
targets only http, https or mailto, LaTeX checked against a list of commands before it is converted. Never
paste a string from a document into HTML. `tests/test_audit_escaping.py` fills every text field with hostile
markup.

**Instructions in a document.** A PDF's text reaches the model inside a fenced field, text a person cannot
see is dropped ([pdf-pages.md](pdf-pages.md)), and the model has no tools. But the page reader writes
whole pages, so an instruction printed in a file can change that document's own result, and nobody may be
asked about it. It reaches no other document or account.

## Privacy, retention and erasure

- **Logs** carry event names, ids, counts and codes: never a file name, an address, document text or an
  exception's message, which can quote the text. Log through `logsafe.log_event`.
  `tests/test_audit_privacy.py` sends marked documents through the whole app and looks for the marks.
- **Retention** is 24 hours after the last work, 7 days if the owner chooses, or 30 days with their
  agreement. From January 8, 2027 (UTC) a document that waits to be converted keeps its 24 hours, for 7 days
  from its upload at most. The table of everything that is stored and when it goes is in
  [operations.md](operations.md), "Retention". What is kept in memory goes with the document, or within
  minutes when another process deleted it.
- **Erasure** (`ops.retention.erase_user`, the same for "Delete my account" and `users delete`) removes every
  row that names the person. A test fails when a table with a user id is not covered. One row of the erasure
  ledger stays, a hash of the random user id, so that restoring a backup can erase the person again.
- **What deletion does not reach:** dead rows until Postgres vacuums, the last 6 daily backups (about a
  week, longer while new ones fail), Railway's request logs with addresses and document ids, and the model
  provider's copy.

### Where document data goes

| Recipient | What | How long |
|---|---|---|
| Railway (the web service, Postgres, the backup volume) | The upload, the results, sessions, logs without content | Until the deletion time; in backups about a week more |
| Anthropic, the model provider | What `sent_material` in `web/recipients.py` lists for the settings (below) | Per its published policy, deleted within 30 days; longer for what its safety systems flag |

Always sent: pictures of equations and figures with a little nearby text, the course's notation, and
what a reviewer asks to be read. `FEATURE_IMAGE_PAGES` sends a picture of each scanned or handwritten page.
`FEATURE_PAGE_READER` sends a picture of whole pages with their text, and a close-up of figures that need
one; `PAGE_READER_SCANS` and `PAGE_READER_TYPED_PAGES` name the scanned and the typed pages among them.
`FEATURE_SECOND_LOOK` sends each of those pages once more with the finished page's words. No file name, no
address and not the PDF file itself. There is no agreement for zero retention, and documents are not used
for training.

**A setting that sends something new needs its row in `MATERIALS` first.** Production refuses to start
while a setting that is on is not stated on the privacy page with its date, or before the day the page gives
for its start (`ops.launch.sent_material_problems`).

## Rotating the session secret

`SESSION_SECRET` signs the session cookie. To change it without signing everyone out:

1. Make a new value: `python -c 'import secrets; print(secrets.token_urlsafe(48))'`.
2. Set `SESSION_SECRET_PREVIOUS` to the old value (several, separated by commas, if you rotate again before
   step 4), set `SESSION_SECRET` to the new one, and redeploy. Cookies signed with either are accepted. Each
   must have at least 32 characters.
3. Wait 7 days, the life of a cookie.
4. Remove `SESSION_SECRET_PREVIOUS` and redeploy.

**If the secret leaked,** do not wait: set the new one with `SESSION_SECRET_PREVIOUS` unset. Every session
ends.

Either way the secret is also a key for three things that accept only the current one. Pages that are open
lose the addresses of their large pictures until they are loaded again. A repeated upload is no longer
counted as the same file in the usage events. A person who deleted their account today and signs up again
starts the day afresh.

A leaked provider key: make a new one, change the variable on the service, then delete the old key at the
provider.

## Residual risks, accepted for the beta

- LibreOffice and LaTeXML are large programs in front of files from the internet. Confinement contains a flaw
  in them and does not prevent it. `OFFICE_INPUT_ENABLED` and `FEATURE_LATEX_SOURCE` turn them off.
- A flaw in the kernel, in Landlock, in seccomp or in bubblewrap is outside every layer here. The Landlock
  backend's own gaps are listed above.
- A parser child that is taken over still has the web process's user. It can read the system's folders and
  the model files, and use its own allowance of time and memory.
- An instruction printed in a document can change that document's result without anybody being asked.
- Rate limits, the upload gate and uploads that arrive in pieces are in memory, for each instance. With two
  instances a piece could reach the wrong one: the page then sends the whole file.
- `/healthz/ops` is public and has no rate limit. It answers one word; what is late is shown to admins only.
- A scheduled GitHub job finds a scheduled task that stopped, and GitHub turns such jobs off after 60 days
  without a commit to the public repository.
- The session cookie can be read by its owner. A converted page opened from disk has no policy header; it is
  built to need none.
- pandoc makes the Word export from our own HTML without the sandbox.
- Deleted documents stay in backups for about a week and at the model provider for up to 30 days.
- A person with a linked address whose Google account was recorded before addresses were bound must sign in
  with it once before their other addresses accept a new account.

## Checking a change

The audits are `tests/test_audit_*.py` (access, CSRF, headers, escaping, uploads, privacy, limits),
`tests/test_job_shares.py` (every document route for every kind of person),
`tests/test_sandbox*.py` and `tests/test_source_escapes.py`. The files made to hurt the app are in
`tests/workflows/hostile_set.py`, each with the one way it must end; add a file there when you find a new
way to hurt it. On a server, run `readablestem ops sandbox-probe`.
