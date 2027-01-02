# Web app

How the hosted app works, in the order a document goes through it: sign-in, upload, conversion,
review, download. It is for somebody who has to change this part or run it, with the code open. Most
modules under `src/readablestem/web/` begin with a docstring that says how that module works in
detail; this file says what the parts do together and what must stay true.

Security rules are in [security.md](security.md), scheduled jobs, retention and alerts in
[operations.md](operations.md), production settings in [deploy-railway.md](deploy-railway.md), and
what the converted file holds in [output.md](output.md).

## Run it locally

Put this in `.env` at the root of the repository:

```
ENV=dev
DEV_LOGIN_ENABLED=true
FAKE_MODELS=true
ADMIN_EMAILS=you@example.edu
CONTACT_EMAIL=you@example.edu
```

Then run `uv run readablestem serve --reload` and open <http://127.0.0.1:8000/dev-login>. Tables are
made at the start in a SQLite file under `.local/`. `FAKE_MODELS=true` answers model calls with
made-up text, for free. With neither that nor an API key every conversion stops with
`model_not_configured`.

To see real answers without paying again, set `MODEL_ANSWERS_FILE` to a file of recorded answers and
`MODEL_ANSWERS_OFFLINE=true`; a question that is not in the file then fails instead of being sent.
Recorded answers, fake models and the dev sign-in work only in `ENV=dev` or `test`. The session
secret of a development server is random at each start, so a restart signs you out unless you set
`SESSION_SECRET`.

`readablestem users {allow,deny,unblock,link,unlink,delete,list}` manages accounts from the command
line; `allow --admin` makes an admin.

## Settings

Every setting, its default and its reason is in `Settings` (`src/readablestem/config.py`);
`.env.example` lists the ones people set. What production uses is in
`src/readablestem/ops/production.profile.toml`. A server that would be unsafe refuses to start:
production needs a daily spend cap, a daily page limit for each person, a long session secret, a
migrated database and no development sign-in.

Constants that are not settings stand at the top of the module that uses them.

## Who may do what

Every route takes its user from one of the dependencies in `web/deps.py` (nobody, signed in, admin),
and every route about a document finds it through one function, `job_access`, which knows three
rights:

| Right | Who has it | What it allows |
|---|---|---|
| view | a person the document is shared with | the document page, the student page, downloads, the review record |
| review | the same, when the owner chose it | the review screen and every decision on it |
| owner | who uploaded it | everything, including delete, retry, settings, sharing |

A document that does not exist, that belongs to somebody else or whose time is over gives the same
404, so an address tells a stranger nothing. A person with too little right gets a 403. Admins have
no way into other people's documents.

`ROUTES` in `tests/test_audit_authz.py` lists every route with who may call it, and the test fails
for a route that is not in it. Add a new route there. Everything that changes something is a POST
with a CSRF token, and a delete asks on a page of its own first, so it works without JavaScript.

## Sign-in

Google and Microsoft are the only ways in; there are no passwords and no links by email. Google
signs in by verified address. Microsoft accepts only the directories in `MS_ALLOWED_TENANTS`. The
checks on the token, the session cookie (seven days, ended everywhere by signing out) and the rate
limits are in security.md, "Sign-in and sessions".

A page asked for while signed out is remembered in the session cookie, and signing in goes back to
it (`web/return_to.py`). Only addresses of this app's own signed-in pages, with ids and numbers in
the query, are remembered, so it cannot become an open redirect.

### Identities and nOAuth

A person is recognized by provider, issuer and the token's `sub`, never by the address in a later
token (`web/identities.py`). The address is used once, to link a new identity to an account.

That one use is where the risk is. Anybody can create a Microsoft directory and put any address in
it, so an address from a token proves nothing by itself. Three rules hold it: the directory must be
on the allowlist, an address whose domain the directory has not verified (`xms_edov` false) is
ignored, and `preferred_username` never proves an address. An account that signs in with an address
is linked to one Google `sub`; the same address with another `sub` is refused, because the address
may have been given to somebody else.

What is left: a second identity with the same address, from an allowed directory, can be linked to
the same person. The administrators of an allowed directory are trusted with the addresses in it.

If the Microsoft app registration is replaced, every `sub` changes, and people are linked again by
address at their next sign-in.

An admin can link up to five other Google addresses to one person (`web/linked_emails.py`). Removing
a link ends that person's sessions.

### Sign-up modes and access tiers

`SIGNUP_MODE=allowlist` (the default) refuses a verified sign-in that has no account and stores
nothing about it. `SIGNUP_MODE=open` makes the account, unless the day's new accounts
(`MAX_NEW_ACCOUNTS_PER_DAY`) are used up. In both modes `is_allowed` alone decides whether an
existing account may sign in, and it is asked on every request. Going back to `allowlist` stops new
accounts only.

With Microsoft, open sign-up needs an address the directory vouches for (`xms_edov` true). Such an
identity is not linked to an invited person or an admin, unless it was linked before sign-up opened;
they are told to sign in with Google.

There are two tiers (`web/access.py`). An admin, the command line or `ADMIN_EMAILS` makes an account
*invited*; sign-up makes it *open*. Adding an open account to the allowlist makes it invited. The
open tier has:

- fewer pages a day, and a daily allowance of model reads from the review screen;
- fewer files in one upload, which is also how many documents may wait at once;
- a shared pool of money a day (`OPEN_TIER_DAILY_SPEND_CAP_USD`) and a limit for each person inside
  it. When the pool is spent, open accounts wait until midnight UTC and invited people go on.

Public pages take their wording from the mode: a template that speaks of an invitation must ask
`signup_open`, and `readablestem ops launch-check` checks that it does.

**Deleting an account is not a reset.** What the account used today is kept for the rest of the UTC
day under a keyed hash of its address (`web/tombstones.py`), and an account made again the same day
starts from there. Without it one person could empty the open pool by signing up again and again. A
second table, `erasure_ledger`, keeps a hash of every erased user id for ever, so that restoring a
backup can erase the same people again (operations.md, "Backups and restore").

## Forms: the one submit rule

A form sent twice is answered as it was the first time. The `form()` macro
(`templates/components/forms.html`) puts a random token in each form, and `submit_once`
(`web/forms.py`) stores the token in the same transaction as the action, with the answer. A second
request with that token and the same fields gets the stored answer and runs nothing; with other fields it is a request
of its own (an upload has only its token). A request that failed keeps no
token, so it can be sent again. One that ended after it had saved something and before it could store
its answer (the server stopped, or lost the database) leaves a token without an answer: its repeat runs
nothing and goes back to the form's page, with a notice to check there.

Draw every new form with the macro and add it to `FORMS`. The token does not replace the CSRF token,
which is checked first. Rows hold no document content and go at sign-out, with the account, or after
seven days.

## Uploads and limits

`POST /jobs` takes one or several files. The order of the checks matters: each one costs more than
the one before it, and nothing is counted against a person before the file is known to be usable.

1. The rate limit, then whether the day's money is spent or storage is full. These answer before the
   body is read.
2. One upload for each person at a time, and a limit on all bodies being received together. A body
   larger than the person may still store is refused unread.
3. The body is read with a size limit and a time limit, so a slow sender cannot hold a place.
4. The CSRF token, the course and the earlier version if one is named. Both must be the person's
   own.
5. One of three places for checking files. Each file is then opened in a confined child process,
   never in the web process: is it a PDF, is it encrypted, how many pages, how large are they. The
   next files of the same upload are checked beside it, in the places nobody needs, all but one. With
   eight processors six files may be checked at once, not three, while enough memory is free
   (`uploads.checks_at_once`).
6. The job is stored in one transaction with the pages it uses. The same transaction checks how many
   documents the person has waiting, how many are kept and how much they take.

A single file leads to its document page and several lead to the batch page.

An upload over 4 MB comes in pieces when the browser runs JavaScript (`web/pieces.py`), because the host
ends a request that takes over five minutes and a broken request starts again. `POST /jobs/pieces` begins
it, `POST /jobs/pieces/{sent}` takes 512 KB at a time, in any order and more than once, and then
`POST /jobs` comes without the files and does all of the steps above with the ones that arrived. The
pieces are held in memory only: one upload a person, two of the largest in all, until the form is answered
or 10 minutes after the last new piece. When there is no room, or the server was started again and the
page cannot begin again, the form is sent with its files as without JavaScript.

The limits are in `Settings` and in the constants of the upload code; `/limits` shows people the
ones that concern them. Refusals are sentences from `web/messages.py` that say what to do next.
Several files are judged one by one: a bad file does not stop the others, and the same file twice in
one upload is taken once.

**Pages are counted at upload, not when converted**, by one conditional UPDATE, so two uploads at
once cannot pass the limit. They are given back on the same day in three cases only: the person
cancels before the conversion has begun, a LaTeX or Word file stops before the first model call
(but not one that ran out of time or memory, or took over two minutes), or the file fails because
every page is scanned or handwritten and those are not read. Everything else has cost something.

The exam box marks a document as an exam or quiz: figures are then described without giving answers
away. The student's page and files never say it.

A document is kept for a day after the owner's last work on it, or for seven days when "Keep for 7
days" is ticked. The third choice keeps it for thirty days from the upload and is also the
permission for the developer to look at the results; without it nobody else may. While questions are
open, the review says the time under each one to the owner of a document kept for a day. The rules
and every sentence about them are in `web/retention.py`; the deletion itself is in operations.md,
"Retention".

The day of a document uploaded before January 8, 2027 (UTC) runs from the upload while it waits, so one
that waits for the next day's money can be deleted before it is converted. One uploaded from then on
keeps its day while it waits, for 7 days from the upload at most, and has all of it from the end of its
conversion ("Retention" in operations.md). A time the owner chose is not moved. The page of a document
that waits says when it is deleted, and offers "Keep for 7 days" when the wait may be long, as does the
page of its upload for all its documents.

### Scanned and handwritten pages

With `FEATURE_IMAGE_PAGES` on, a page without text of its own is read from its picture. The upload
and the document page say how many such pages there are. They cost more, so they have a dollar limit
of their own for each page and each job, and the job's limit rises with their number up to that
maximum. With the switch off they stay in the file as pictures marked "Not converted", and a file
that has only such pages is refused and its pages are given back.

### Word and PowerPoint files

LibreOffice turns a `.docx` or `.pptx` into a tagged PDF in a child process
(`web/office_convert.py`), and the PDF then goes through the checks above. The Word file itself is
not kept. The kind is decided by what is in the file, never by its name. The form offers only the
kinds whose LibreOffice component is installed.

The checks before LibreOffice runs must stay before it. **LibreOffice fetches the address of a
linked picture**, so a file with any link to the outside except an ordinary hyperlink is refused, as
are macros, entity declarations and archives that unpack to too much. One conversion runs at a time;
a second person waits a few seconds and is then asked to try again.

The child also counts what a PDF would lose: tracked changes, comments, hidden slides, speaker
notes. Tracked changes hold the document at "look first" until a person has looked, because the file
may show words that were deleted.

### Word files read from the file

With `FEATURE_WORD_SOURCE` on (it is off in production), a `.docx` is read directly: headings,
lists, tables, alt text and equations come from the file and not from a picture of it. pandoc reads
a working copy made from the parts it needs (`source/docx_package.py`), never the upload, so it
cannot follow a link or print a hidden part. The reader is `source/docx_reader.py`.

A file this path does not support goes to the PDF route above: an earlier version is named, it is
too long for one job, or the server has no pandoc or no working sandbox. A file the gate calls
unsafe is refused and never handed to LibreOffice.

### LaTeX source

With `FEATURE_LATEX_SOURCE` on, the form also takes a `.tex` file or a `.zip` of a project. TeX is a
program, so LaTeXML runs in the sandbox (security.md, "Running uploaded TeX"), and the form offers
source only while the sandbox probe passes. The way through it:

1. `web/archive_intake.py` unpacks with limits on size, number, depth and names. Each is checked on
   the directory of the archive and again on the bytes, because a header can lie.
2. `source/lint.py` refuses the plain forms of a shell escape or a path outside the project, with a
   clear answer. It is a kindness and not the protection: TeX can build any command from characters.
   The sandbox is the protection.
3. `source/intake.py` finds the main file. When there are several candidates the person has to name
   one.
4. Classes and packages are looked up in `source/support.py`. One that would put something wrong in
   front of students is refused by name: the `exam` class, read without its rules, would show the
   solutions.
5. Pages are estimated for the daily limit: one for every 3,000 characters of TeX or one for each
   figure, whichever is more.

The conversion child checks the same bytes again and does not trust the first answer. Then LaTeXML's
output becomes elements (`source/ltx_reader.py`): equations are exact, figures go through the
ordinary figure step. The reference list is the project's compiled `.bbl` when that holds every
entry the text cites and LaTeXML can read it, else one LaTeXML makes from the `.bib`. A source that
would lose content outside a formula stops the job with a message naming the files or commands, and
nothing partial is kept. A formula LaTeXML could not read is a decision for the person.

### Several files in one upload

Each file becomes a document of its own. The outcome of each is stored for an hour
(`web/upload_result.py`) and the POST answers with a redirect, so a reload sends nothing again. All
files share one time budget for the checks; the ones not reached are named and can be sent again.

### The batch page

`/app/batch/{id}` shows one row for each file of an upload, in the order sent, with its state as it
is now. It polls while anything is unfinished, says the counts in a live region when they change,
and offers "Download all" when nothing is waiting. Above the rows it names the first document that
stopped, says how many did, and links to its page. When documents may wait for the next day, it says
when they are deleted and offers "Keep for 7 days" for all of them
(`POST /app/batch/{id}/keep`). The file names are document text, so the row
behind the page goes after an hour; the documents stay in My documents.

### Large files in parts

A PDF over the page or size limit is kept for up to the ordinary retention time while the person
chooses pages (`web/pending.py`, `web/routes/parts.py`). At most two such files wait for each
person. Nothing is counted or sent to a model until parts are chosen. Parts are suggested at chapter
starts where the PDF has them.

Each part is cut out in a child process and becomes a document of its own, counted in the same
transaction as its pages. With six processors or more the next parts are cut out and checked beside the
one whose turn it is, in the places for checking files; they start in order all the same. Parts whose pictures are
shrunk are cut one after another: 100 scanned pages can hold a place for half a minute, and other people's uploads would
wait for it. The file remembers which pages were started, so choosing the rest the next day cannot convert a page twice. "Combine the parts" joins the finished ones into one file
(`web/combine.py`).

### Download all

`web/bundle.py` puts finished documents with no open decision in one zip, with their review records.
A document with open decisions is a draft and is never in a zip. The zip is made in memory and sent as it is
made, one document at a time, so it has no limit on number or size: it holds all the documents a person may keep
(40). The browser therefore does not know its size beforehand. A refusal is a page as long as nothing was sent; a
failure after that, or the account deleted meanwhile, ends the connection, so the browser says that the download
failed. "Download everything" on the account page is made the same way, in all three file types.

## Sharing

A document can reach other people in three ways, and the words keep them apart. *Posting* is what
the instructor does with the downloaded file. *Sharing* gives a named person access here. A course
grant shares everything in a course.

### Sharing a document with named people

The owner types an address and chooses view or review (`web/shares.py`). There is no link that works
without signing in, and the app sends no message: the owner passes the address of the page on. At
most ten people for each document.

The person must be signed in with exactly that address, and the sign-in must have proved it. There
is no rule for domains or aliases, and a linked address does not count. Only the owner may delete,
retry, change settings or share further, and conversion and model reads always count as the owner's.
Each decision of a shared reviewer is stored with who made it. Taking a share back works at the next
request.

When the last question of a document is answered, the review leads to the next document with questions:
the person's own first, then those shared with them to review, in the order of "Shared with you".

### Course grants

`FEATURE_COURSE_GRANTS` (off) lets the owner of a course give a person the right to view or review
every document in it, including later ones. It uses the same two rights and the same check as a
share. What has to be true before it is turned on is in deploy-railway.md, "Before
`FEATURE_COURSE_GRANTS` is turned on".

## The sample document

The upload page offers a sample: a finished document put in the person's list from files in
`web/demo/`, with no model call (`web/sample.py`). It uses no pages and no money and is left out of
every count. The person can change and delete it like any other.

## Conversion

### Worker

`readablestem serve` runs four worker threads in the web process (`web/worker.py`). A worker takes a
job, holds it with a lease that it renews, and runs the conversion in a child process. If the
process dies the lease ends and another worker takes the job. After three such ends the job stops,
because a file that kills its worker would do it for ever.

`web/fair_queue.py` decides which job is next: people take turns, so a person with twenty files does
not hold up a person with one. Two long documents (over 20 pages) never run together, and a job
starts beside another only while there is memory (`web/free_memory.py`) and money for all.

The money is what the pages of each running job and of the new one may cost, at twice the planning
rate, and one call more for each (`ops.limits.set_aside_usd`, `DbSpendGuard.short_of`), under every
limit they share. It does not cover all that their calls reserve at one moment, which is two to four times
what they cost.

Up to four jobs run at once (`CONVERSIONS_AT_ONCE`). A third and a fourth start only while all of them
together read at most 32 pages at the same time (a job reads at most 16). The model requests of all
jobs together are never more than those of two, 32 with `MODEL_CONCURRENCY=16`
(`isolated_convert.Turns`): when all are out, the job that began first gets the next one.

A Word source runs alone, because pandoc needs its threads. A LaTeX source may run beside one PDF.
Where the service has fewer than four processors (`free_memory.processors`: its container's share, or
those it may run on), one of more than 5 pages (`LATEX_BESIDE_PAGES`) runs alone: LaTeXML has two
minutes by the clock, and on one processor a PDF beside it takes more than half of that. Two LaTeX
sources never run together, because LaTeXML runs once at a time on the machine. A LaTeX source that
runs out of the two minutes while another job converts goes back into the line and then runs alone,
once (`Worker._again_alone`).

A job has a time limit that grows with its pages and with the calls it may make
(`job_time_limit_s`). The workers also run the hourly purge and, when idle, make files of older
releases again. A deploy stops them as described in operations.md, "Shutdown on a deploy".

### The conversion child

The PDF is read in a confined child with no keys, no database address and no network
(`web/isolated_convert.py`, `web/conversion_child.py`). It asks the parent for each model call, and
the parent holds the money, the keys and the database. The parent never unpickles what the child
sends: the child read the hostile file, so its messages are JSON and plain bytes with size limits. A
crash, a hang or too much memory costs one job.

The finished HTML is made in a second child (`web/finished_page.py`), so a long document does not
slow the pages of everybody else.

### Spend cap

`web/spend.py` holds the promise that a day cannot cost more than `DAILY_SPEND_CAP_USD`. Before each
model call its worst-case cost is reserved by one conditional UPDATE; after it the real cost
replaces the reservation. The order is what makes it a cap: a check followed by a call would let two
workers through at once. The same way of counting holds four limits:

- the day, for everybody;
- the day for all open accounts, and for one open account;
- one job, in dollars and in calls;
- one page, inside the job.

A call that does not fit only because calls in flight hold the rest waits until some of them settle,
whichever job they are of, for six minutes at most (`core.budget.JobBudget.reserve`). It does not wait
when the money is spent, or when its job is over or canceled. A re-read of one element, which somebody
waits for, is refused at once.

Each reservation is a row, so one left behind by a process that died is released when the job's
lease ends or at the next start. The day begins at midnight UTC. When the day's money runs out,
queued jobs wait for midnight, and a job that is being converted stops, keeps what it has and offers
"Try again". Messages to instructors give limits in pages and times, never in money.

### When the model service does not answer

A failure costs time, not pages. A 5xx, an overload, a refusal for the rate or a connection that
could not be made pauses every request of the process, and the request is sent again for about a
minute (`models/base.py`, `next_send`). While the service answers nobody, a request that did not
cause the failure itself goes on asking every 30 seconds, for up to ten minutes and never past the
job's own time: `web/worker.py` keeps three minutes and ten seconds a page to finish the file. Such
sends cost nothing and are not counted as calls. A stop of the server, a cancel or "Delete now" ends
the wait. After 15 seconds the document's page says that the service is slow. "Read it again" waits
one minute only, since somebody is watching.

When the last five requests to one model within ten minutes all failed, when requests have waited 90
seconds, or when the service refused the account, `web/provider_health.py` stops claiming jobs and
asks one tiny question a minute until it is answered. Waiting documents say that they wait.

### How a conversion ends

`web/outcome.py` has `FAILURES`, the one table of stop codes: the sentence people read, and whether
the cause lies in the file or in the service. Only a service cause offers "Try again". A new code
needs a row there. A job can also finish with pages missing, when a limit stopped it; the document
page then names the pages, and they stay in the file as pictures.

A notice and a stop code hold codes, ids and counts, never document text, so they can be logged and
counted.

### Trying a document again

"Try again" starts the same document again (`web/retry.py`). It takes no pages. A person has three
tries for each document; going on after the day's money ran out or after a cancel uses none. After a
new release a finished document can be converted again once, and if that does not finish, the
earlier file comes back.

What the models already answered is kept with the document (`web/step_cache.py`), under a key made
from the whole question. So a second try pays only for what is missing, and a changed prompt or
model never gets an old answer. From the day in `ANSWERS_KEPT_FROM` they stay after a document is
finished and also answer the same question in another document of the same person, never of anybody
else. They go when the document goes. The privacy page states this; change both together.

### Revised versions

A person who uploads a new version of a finished document can name the earlier one. When the
conversion ends, the decisions are put on the new file (`web/carry.py`) and so are the edits that no
decision covers (`web/carry_edits.py`).

The rule is strict: a decision moves only to an item that is the same as the one it was made on, in
what it shows and in what was proposed. Anything else is asked again and counted on the document
page. A decision on the wrong equation is worse than one more question.

A paragraph or list item that the page reader was unsure of keeps its answer when its words, its
picture and the doubts are the same. A doubt that was not there before, or not in that place, asks
again, and so does any other new question about its words. An accept of any other item is not kept
where the reader has another doubt about it now; a changed heading level or table stays, and asks.

The same is done when a document is converted again. An equation inside a line has no picture of its
own on a page that is read whole, so in the same file it is known by its place, the words around it,
its number among the equations of the block and the LaTeX that was read (`web/carry_places.py`). Two
that cannot be told apart are not matched. In a new version this is done on each page that is the same
in both files: drawn, it has the same pixels, and no other page drawn does. The pages with such answers
are drawn before the result is stored (`worker.Worker._same_pages`), for at most half a lease; a page that
is not drawn, or an earlier file that is gone by then, asks again. Where another formula was read in the
same place, it asks again. The document page says what was not kept, also after "Convert the missing items".

The review edits of a document converted again stay the same rows. Where the ids moved, each row and
the ids in its snapshots are changed to the ids their items have now (`web/carry_rows.py`), so the next
conversion, the review record and the counts still read them right. No row is added. A row whose item
is gone is marked with `-gone`; it stays in the record and is not carried again. When a row had to
change, the document counts as written, so a form or an Undo from before is refused.

What this needs of the earlier version is copied at upload (`web/carry_snapshot.py`), because the
earlier document may be deleted while the new one waits. The copy goes as soon as it has been used.

### Stable ids

Elements have two ids. `Element.id` (`p3-e12`) is a position, so a paragraph added above it renames
it. The stable id (`core/uid.py`) is a hash of what the element is. It is worked out when needed and
never stored; decisions and pictures are keyed by the position, and follow it when it changes. Every
route that takes an element id takes a stable one too, and one that names nothing is a 404, never the
nearest element. When the way of making it changes, add a new version beside the old one, so that
older addresses still work.

## Courses and notation

A course is a name, some documents and a list of what symbols mean (`web/notation.py`). It belongs
to one person. The list goes into the conversion of the course's documents ([steps.md](steps.md)): a
vector the instructor writes in bold is read as one. The model is sent about 10 to 24
symbols, as many as fit; for a longer list the course page and the document's page say how many.

Entries are typed on the course page or suggested from the course's documents and from answers in
the review. A suggestion is never added without the person. Course names and symbols are user
content and never go into logs.

## Job states

`web/states.py` works out one state for each document, with its label, its badge, its group and the
next step. Every page takes them from there. If a page needs to say something new about a document,
add a state; do not write the words in a template, or two pages will disagree.

The states fall in four groups: *needs you*, *working*, *ready* and *canceled*. A finished document
is "Ready" only when no decision is open and no notice holds it. "Look first" is for a notice that
no decision stands behind, such as tracked changes in a Word file.

### What was checked

The document page, the review record and the student file each say what was read and what was not.
The counts come from `pipeline/checked.py`, and the notices that a page can show are listed in
`core/page_checks.py` with whether each needs a person. A check with no row there cannot be written.
So "everything was converted" is never said while something measured says otherwise.

## My documents

The list (`web/documents.py`) is ordered as things to do: what needs the person, what is working,
what is ready, what was canceled. It is polled while anything converts, so **it never reads a stored
result**. Title, open decisions and state are columns of the job, set whenever a result is stored.
Do the same for anything new in the list.

## The job page

`/jobs/{id}` is the document's page: one headline from its state, the next step, the downloads, and
below them what was checked, settings and sharing. It is swapped in place when the conversion ends;
the page is never reloaded under a reader.

- The state is said once, in one live region.
- A document with open decisions can be downloaded as a draft, after a question. The draft carries a
  banner. The question is tied to the version it was asked for, so a "yes" is never used for a later
  file.
- "For students" holds what changes the student file: title, contact line, language.
- A page at the edge of which text is cut off is named, because the PDF has lost it and nobody can
  put it back.
- A deleted document shows its owner that it was deleted. Everybody else gets the 404.

### After a download

Two optional questions stand under the download link (`web/feedback.py`): will you post this file,
and about how many minutes did it save. The answers are usage events and hold no text.

## Review screen

`/jobs/{id}/review` asks one question at a time beside the page of the PDF it is about
(`web/routes/split.py`). The rules of a decision are in `web/review.py`, and `web/routes/review.py`
stores it.

### Which questions, in which order

`core/triage.py` decides whether an item needs a person and how much it matters; every count uses
it. Decisions come in bands: content that could not be made at all, then what may be read wrongly,
then the order of a page, then a picture the model was not sure of, then weak structure in older
results. When the first three bands are done the screen says that only lower-risk ones are left, and
that the file stays a draft until those are answered too.

Places with the same doubt and the same answer are one decision. **There is no way to accept many
different proposals at once.** Every question asked could change what a student reads, so each is
opened.

### The answers

- *Accept* uses the proposal. It is refused when the proposal failed a check, and when the person
  has changed a field, so an edit is never dropped silently.
- *Save* uses the person's version. It goes through the same cleaning and checks as a model's
  (`web/edit_check.py`). LaTeX that cannot be converted is never saved. LaTeX that differs from the
  PDF's own text where the meaning changes is saved only with "Use my edit anyway", since the PDF's
  text is sometimes wrong; the choice is recorded. Small differences are saved and listed.
- *Keep as it is* leaves the original, and the button says what students then get. A figure with no
  description needs a ticked box as well.

Where only the tool's own output speaks for an answer, no button is made to look like the right one.
What a check found is explained by `web/messages.py`; a new check code needs a sentence there, and
`tests/test_web_review_messages.py` fails until it has one.

After an answer the next question takes the focus, with a line that says what was done and an Undo.
Undo puts back exactly what the last write changed, from the copy stored with it, and only while
nothing has been written since.

**A decision is one transaction**: lock the job's row, refuse a form from an out-of-date page, apply
and check, store a `ReviewEdit` with the state before and after, mark the file out of date, count
the write.

The next question and the picture beside it need the whole result again. The web process keeps the
last one it read of each document for them (`web/read_results.py`), 64 MB in all and five minutes
after the last use. It is used only while the row still says what it said when that result was read.
An edit of a line looks up its page in it too.
It is only shown: a write always starts from the locked row. A route that shows it must not change it,
and code that stores a result without raising a count must change something in `_made_from`.

### Stale tabs

Each review form carries the version its page was drawn at. A write on an item is refused only if
something since then changed one of the items it touches, so two tabs can both save. A write that
depends on the whole document, such as Undo or leaving a page out, is refused after any change. A
refused form gets a 409, shows the decision as it is now and keeps what was typed.

### When the session ends

A form posted while signed out is not saved, says so, and signing in returns to the question or the
page it was on (the browser's `Referer`, of this site only, through `safe_return`). With
JavaScript, what was typed is kept in the tab (`sessionStorage`) and put back. The draft never
goes to the server (the LaTeX check while typing sends the field, and stores nothing), another
account in the tab does not see it, and signing out or deleting the account in the tab deletes it.
The same holds for the title, the problem report, a new course, a course's name and its symbols.

A form that replaces a saved text (title, course name, symbol) carries a mark of the text it was
drawn with. If another text was saved since, the save is refused once with a 409 or 422 that shows
the newer text, and saving again replaces it. A save refused for a mistake in the form keeps the
mark, so the newer text is still shown before it is replaced.

### The page and its marks

Page pictures are drawn when asked for, by a child process, from the stored upload
(`web/page_images.py`). Nothing is stored on disk or in the browser; the web process keeps recent
ones in memory behind the access check. There are limits on drawings at once for a person and for
the server, taken before the PDF is loaded, so many requests cannot fill the memory. A picture in
memory, or a request that waits for the same picture, takes none of the server's. If a picture
fails the decision still works.

An answer leads to the next question, so the server starts on that question's picture as soon as the
answer is sent (`next_picture` in `routes/split.py`), two trips before the browser asks for it. It
does not while earlier pictures of that person are still being drawn.

One child process that has already started waits for the next question about a PDF
(`web/probe_child.py`), because starting is most of the time. It answers one question and ends; it
is never used for two files.

Each item is a link on the picture, at least 24 CSS pixels each way (`web/marks.py`). Their
positions are rules in one `<style>` element, and that answer's security policy allows it by its
hash. So every way of showing the screen must go through the one function that sets the policy
(`split_page`), and no htmx fragment may bring marks.

### The table card

The card shows the table as the student would get it, written by the same serializer as the output,
beside the picture. Its findings name the cells that differ. A person can change one cell, set the
headers, use the grid read from the PDF, or say it is not a table.

Each change is saved by itself, and the table stays open until every required check passes, so one
corrected cell cannot settle a table whose headers are wrong. A data table with no header cannot be
accepted. A change that would break the grid is refused. A cell that is also an equation of the
document is one reading: changing either changes both.

### Rough edges

"Not a table" writes the table as text, and is refused for a grid with no text or with math that the
PDF gives flat (a stacked fraction). A grid read from the PDF that holds such math cannot be
accepted until those cells are typed as LaTeX.

### The page tools

"Change page N" is for what no question covers (`web/page_edits.py`, `web/routes/edits.py`): change
words, make a line a heading, a sidebar or a quotation, split a paragraph, leave a paragraph or a
page out, add a picture or an equation that was missed. An equation inside a line of text cannot be
added this way.

Three rules hold for all of them. Nothing is deleted: what is left out is moved aside, can be put
back, and the student page says that something was left out. A tool refuses what would hide
something: a paragraph that holds an equation, that a link leads to or that an open question is
about cannot be left out. And each is a review write with an Undo.

"Change the words" on a question or a note leads to the field itself. Saved from a question, the
words lead back to it while it still waits for an answer, and on to the next one when they answered
it. Saved from the list of the page's lines, they lead back to the page's tools.

### What the model costs here

Reading a marked region, reading an equation again and reading a table cell are the only review
actions that call a model (`web/reread.py`). Each reserves its cost like a conversion's call, runs
one at a time for each person with no transaction open, and always ends in a question for the
person, however sure the model was.

### Working without a mouse or without JavaScript

Every step is a link or a form. JavaScript adds the keys N, P, A and E, which can be turned off. A
moves to the main answer and Enter chooses it: no single key ever decides. E goes to the first field
of the question, or opens the words of the paragraph it is about.

"All items" (`?list=1`) lists everything with its state. An item kept as a picture can be described
in words. "Compare with the PDF" shows each page beside the student page. After the last decision a
person may state that they read the whole document against the PDF. The student file then says that
the instructor read it, and on which day; any later change takes the statement back. The tool does
not check it, and the sentence must never say that it did.

### Notes and reports

Notes from the page reader and from its comparison with the PDF's text are shown beside their page.
They are for the reviewer and are not in the student's file. "Report this item" stores a short
message with the item's ids, its kind and a code, never its picture or text; admins read it at
`/admin/reports`.

## The student file

### The output version

`output_version` counts the versions of a document that a student could tell apart, and the page
prints it. `output_changed` (`web/output.py`) is the only code that raises it or marks the stored
file out of date. Call it for a new setting that changes the file, and do not call it for one that
does not, such as a share. It is separate from `result_version`, which counts review writes and is
what the forms compare.

### Making the file again

The file is made again when somebody asks for it and not after each click, so a run of decisions
costs one render. Every route that hands out a file or says something about it goes through one
function, `current_file`. It asks whether this person may have the file, makes it again if it is out
of date, and **asks again** before it answers, because a share or a decision may have changed during
the render. The render holds no lock and no database connection. The result is stored only if
nothing it was made from has changed; the third try holds the row, so it always ends.

A draft is drawn from the stored result and is not the student file. While questions are open, the
routes that show or hand out a draft leave the student file out of date (`draft_alone`), and a title,
a contact line or a language that is saved only marks it so, as an answer does. The job page leaves
it too: it lists the structure checks of the last file made, says that they are from before the
latest changes, and has a link that runs them now. The file is made for that link, for the review
record, which lists its checks, for Listen, and once the last question is answered.

After the last answer, and after a new title, contact line, language or read-through of a finished
document, the next page does not wait for the file. The file is made once that page is sent
(`files.made_next`), because most people ask for it next; a drawing beside the page would make it
slower. Somebody who asks meanwhile waits for the one being made, and a change that comes meanwhile
leaves nothing stored, so nobody is given the file from before it. It is made this way only when no
other drawing is going on in the process, and not when somebody finished another document in the
last two seconds (`files.APART_S`), because one drawing slows all the answers and pages beside it.
Otherwise the next request makes it. Until then the job page lists the older checks with the same
words and link (`?checks=0`). It waits for the file, as on any other visit, when one of them did not
pass that must, because the change may have been its cure, and when the file was already out of date
before the change, because the checks are then from before an answer or an edit as well.

`RENDER_VERSION` (`pipeline/assemble.py`) is raised with any change to the markup, the styles, the
words or the speech rules. A file made by an older version is out of date. Idle workers make those
again from ten minutes after a start, when a bad release can still have been rolled back, and a file
that no worker reached is made at its next view.

Rendering takes a turn (`web/drawing.py`): a few long and a few short documents at once, and a limit
on how many wait. A document of a hundred pages takes seconds, and without turns ten of them would
stop the site.

Word, EPUB, Canvas and Common Cartridge files are built from the finished page at the first download
and kept with the document (`web/export_store.py`).

### The student page in the browser

`/view` shows the file as it is, in a sandbox without scripts and without the app's origin. For a
page with many pictures it answers the words first and gives each large picture an address of its
own (`web/view_pictures.py`). The sandboxed page sends no cookie, so that address carries a signed
right, for ten minutes, for one person and one document, and the access check runs again for each
picture. Files people download always hold their pictures.

### Listen as a student

`/jobs/{id}/listen` shows about what a screen reader will say, made from the finished page with no
model call (`web/listen.py`), and plays it with the browser's own voices. A voice that is not known
to run on the person's computer would send the text to the voice's maker, so the page asks before it
uses one. The transcript is kept in memory only.

### The review record

`/jobs/{id}/record` and its CSV say what the tool did, who decided what and when, and what was not
checked (`web/record.py`). It is a record and not a verdict: it never says that a document meets a
standard. The page names the people who decided; the CSV names them only for the owner. CSV cells
that a spreadsheet would run as a formula are quoted. It is made on request and goes with the
document, so it tells the reader to save a copy.

Accessibility offices use it. When it changes, change the example on `/for-accessibility-offices`
and [vendor-information.md](vendor-information.md) with it.

## Usage events

`web/events.py` lists every event: what it means, its code and its value. A row holds a user id, a
name, a job id, a code and a number, and no column can hold document text. A review write also
records what kind of decision it was and how it ended, so that false alarms can be counted for each
release; an Undo writes the same with a negative count. Admins see counts by day and by pseudonym.
How long events are kept is in operations.md, "Usage events".

## Words and times

`web/strings.py` holds the terms that more than one page uses and says which word means what:
*document* and never "job", *item* for what a person decides, *post* for giving a file to students,
*share* for access here, *sample* in the app, *demo* on the public site. Messages say what happened
and what to do next; they do not speak of models, calls or money.

The server stores and prints UTC, in a `<time>` element that `app.js` turns into the reader's own
time. Days for limits are UTC days.

## The demo and the public pages

`/demo`, `/demo/listen`, `/demo/compare`, the sample document and the landing page's table all come
from three files in `web/demo/`: the result, the page and the source PDF. No page asks a model.
Pictures and compiled templates are made while the Docker image is built, and the build fails if one
cannot be made.

After converting the demo again ([eval.md](eval.md), "The public demo"):

1. Run `tests/test_demo_compare.py`. If it fails, choose other pages in `PAGES`
   (`web/routes/demo_compare.py`). Look at the page either way.
2. Run `uv run python scripts/hero_assets.py --font` and commit what it writes.

`PUBLIC_PAGES` (`web/seo.py`) is the list of public pages; the sitemap and `/llms.txt` are made from
it, and every other page asks not to be indexed. The dates come from `web/page_dates.json`, which
`scripts/page_dates.py` writes from git at a release. Icons and the social card are drawn from
`static/icon.svg` by `scripts/brand_icons.py`.

**One text for each fact.** Pages that state the same fact include the same template: who receives a
document (`_recipients.html`, from `web/recipients.py`), how long it is kept
(`_retention_table.html`), when it is deleted (`_deletion_rules.html`), what a new account gets
(`_new_account_pages.html`). Change the template. The privacy page is a promise: `readablestem ops
launch-check` compares its numbers with the settings.

## Headers and caching

`web/security.py` sets the headers; the rules and their reasons are in security.md, "Headers and the
converted document". Every page is `no-store`, except a public page for a signed-out visitor
(`public_page` in `web/routes/pages.py`), which the browser may keep and has to ask about each time;
only its Back button shows the kept page at once. The terms, the status page and the sign-in page
are `no-store`, so Back asks for them again, except in Chrome, which shows a page it has just left
whatever the header says. A signed-out visitor's browser may fetch a few of the public pages before
the click: `static/ahead.speculationrules` lists them, and the comment at `AHEAD` in
`web/routes/pages.py` says which page may be added. No page of a signed-in person is ever fetched
ahead. Static files carry a hash of their content in the name and are kept for a year
(`web/assets.py`), so a changed file reaches everybody with the next page. Write no inline script or
style: the policy blocks it.

## Accessibility of the app itself

Every page works without JavaScript and has a skip link, one `<main>`, a title of its own and a
label on every control. State is said in words and not by color alone. When you change a page:

- **Polling.** Use `web/poll.py`. An unchanged fragment answers 204, so a screen reader is not
  interrupted. A fragment opened by itself redirects to its page.
- **Live regions** say a change of state, not each step. Do not add a second one for the same news.
- **Focus.** After a failed form the error summary takes the focus, and after a redirect the notice
  does. A redirect with a fragment must name something that can take the focus, because the browser
  then ignores `autofocus`.
- **Never reload a page by itself.** Without JavaScript the status page offers a link, and a page
  that refreshes itself only when chosen.
- **Folds.** A link may point into a closed `<details>`; `openAround()` in `app.js` opens it.

`tests/test_web_keyboard_browser.py` walks every page with the Tab key at three widths and does the
main tasks with keys alone. The axe scans cover the pages' states. What the tests do not cover is in
`docs/acr/`.

## Privacy

Logs hold event names, ids, counts, costs and codes (`web/logsafe.py`). An exception is logged as
its type and place, never its message, which can quote a document. File names and addresses are not
logged. Refused sign-ins are not stored. A test runs an upload, a conversion, a review and a failure
with marked text and looks for it in the logs. What is kept and for how long is in security.md,
"Privacy, retention and erasure".

Everything made from a document hangs off its `jobs` row and goes with it. A new table with a user
id must be added to `erase_user` (`ops/retention.py`); a test fails until it is.

## Database and migrations

The schema is `web/db.py`; migrations are in `migrations/`. Development and tests make the tables at
the start. Production refuses to start on a schema that is behind, so `readablestem db upgrade` runs
before a deploy. A schema that is ahead is accepted and logged as `schema_ahead`, so that an earlier
release can be put back (deploy-railway.md, "Roll back"). A migration must therefore leave the
previous release working.

To add one, change `web/db.py`, then:

```
DATABASE_URL=sqlite:////tmp/empty.db uv run alembic upgrade head
DATABASE_URL=sqlite:////tmp/empty.db uv run alembic revision --autogenerate -m "what it does"
```

Read the file it writes. A test compares the migrated schema with the models on SQLite and on
Postgres. A local database made by a start cannot be migrated; delete it.

**A request holds one connection at a time.** The pool has ten. A request that held one and asked
for a second would wait for others that do the same, and every page would stop. Code inside a
session reads through that session (`db.read_scope`), and slow work (a render, a model call, a child
process) happens with no session open.

Waits on Postgres have an end (`db.POSTGRES_BOUNDS`), so a stuck request fails alone. SQLite has no
row locks; a read that asks for one takes the database's write lock instead, so the same code is
right on both.

## Checking a change

| What you changed | Run |
|---|---|
| any page or route | `uv run pytest tests/test_audit_authz.py tests/test_web_pages.py` and the `tests/test_web_*.py` file of that part |
| upload, worker, retry | `tests/test_web_jobs.py`, `test_web_worker.py`, `test_web_retry.py`, `test_web_pipeline.py` |
| review | `tests/test_web_review*.py`, `tests/test_web_edit_*.py`, `tests/test_web_carry*.py` |
| money or limits | `tests/test_web_spend*.py`, `tests/test_web_open_spend.py`, and `uv run pytest -m postgres` |
| the schema | `tests/test_web_migrations.py`, `tests/test_web_postgres.py` |
| how a page looks or takes the focus | `uv run pytest -m browser` with the browser test of that page |

Postgres tests use `TEST_POSTGRES_URL`, or start an embedded server where the development dependency
has one, or are skipped. Races are only real there: SQLite passes tests that Postgres would fail.
Browser tests need `uv run playwright install chromium`.
