# ReadableSTEM: information sheet for an accessibility or procurement office

One page. It describes the beta as it is on December 26, 2026; it is not a contract or an audit.
Where it differs from the live pages, those are right. The repository is `harishm17/readablestem`.

## What it does

An instructor signs in, uploads a PDF of their own course material and gets back one HTML
file: headings, lists, tables, links, figure descriptions and equations as MathML that a
screen reader can read, and on request the same as Word, EPUB or a Canvas package. A model
reads a picture of each page beside the PDF's own text and proposes the words, equations, tables
and figure descriptions. Automatic checks compare what it wrote with the PDF's text. The instructor
answers what ReadableSTEM asks, can edit any part, and posts the file in their
course. The tool assists the instructor. It does not make a document accessible by itself, and
it does not say that a document meets a standard or a law.

A review record (a page to print, and a CSV) lists what was converted, what the instructor
decided and when, what was not converted, and what was not checked.

## What happens to a document

| Question | Answer |
|---|---|
| Who can use it | Anyone with a Google account (or a Microsoft school or work account of a university that is set up), with lower daily limits for new accounts (about 10 to 15 ordinary pages a day, or 5 or 6 dense with equations, and never more than 150); a server can instead be set to an allowlist (`SIGNUP_MODE`). Each person sees only their own documents and can delete their account. Students do not sign in. |
| What may be uploaded | Course material the instructor wrote or may adapt. Not student records or graded work. No school-official or data processing agreement is offered. |
| What is stored | The PDF and file name, images cut from it, the conversion result, the HTML, and the review decisions with their times. The model's answers about its pages, which hold the pages' text: until the conversion finishes, or longer while “Try again” could use them; from January 4, 2027 (UTC), until the document is deleted. From that day, when a document is converted, for the first time or again, and some of its pages are the same as in another document the person still has here, a corrected version for example, the answers about those pages are copied to it and stay until it is deleted. |
| How long | Deleted 24 hours after the instructor last worked on it; 7 days if the instructor keeps it; 30 days if the instructor also lets us look at the results. Deleting by hand is immediate. Backups are kept about 6 days, the last good one longer if new backups fail. |
| Where it goes | Railway hosts the application and database (United States). What the next row lists goes to the model provider's API (Anthropic or OpenAI, as set). Never sent: the PDF file, its file name, the email address. Providers say API data is not used for training by default; OpenAI requests are sent with `store` off; Anthropic's policy is to delete API data within 30 days (longer if flagged). |
| What is sent to a model | Always: pictures of the equations, figures and tables cut from the file, with a little nearby text; a course's notation, for a document uploaded to that course; and a picture of a region or table cell the instructor asks to have read on the review screen. With `FEATURE_IMAGE_PAGES`: a picture of each scanned or handwritten page, only if the instructor asks for those pages to be converted. A picture of each whole page, with its lines of text as a list, to say which lines belong together and in what order to read them. With `FEATURE_PAGE_READER`: a picture of each page the page reader takes (typed pages that hold math, also when they have handwriting or a picture on them; scanned and handwritten pages only if the instructor asks for those pages to be converted, and to the page reader only with `PAGE_READER_SCANS`; every other page of a PDF with something on it only with `PAGE_READER_TYPED_PAGES`, announced on the privacy page before it started), with the page's text, and a larger picture of a figure that needs a closer look, to read the page. With `FEATURE_SECOND_LOOK`: the picture of each of those pages once more, with the finished page's words, to check it. Which of these settings are on in production is in `src/readablestem/ops/production.profile.toml`; the site's privacy page lists what its settings send, with the day each kind was first stated there, and a kind stated before it starts under "Coming changes" with the first day it may start (UTC). |
| Logs and usage notes | Event names, random ids, counts, timings, costs and error categories; for a review decision, fixed categories of what was decided and the software version. No document text, images, file names or email addresses. |
| Accounts | Email address, name and the sign-in provider's id. One session cookie; no analytics or advertising cookies. |
| Who can see a document | Its owner, and people the owner names. Others get the same "not found" page as for a document that does not exist. We look only if the instructor chose that, for 30 days. |

## Where it falls short

- **It makes mistakes, and no test shows fewer serious ones than a good chatbot makes.** In December 2026
  finished pages were graded by AI models that did not know which tool made them; no student or
  specialist took part. A serious error was confirmed on 23 of 840 typed course pages over six
  versions of ReadableSTEM (2.7%, 95% interval 1.7% to 4.1%), and on 1 of 170 in the last. The review had asked
  the instructor about only 2 of the 23. Against Claude Opus 5.6 there was no clear difference in either of
  two tests: 5 pages against 3 of 85 single pages, 4 against 4 of 85 pages in 11 whole files. Those files had
  been used for repairs before, and 3 of ReadableSTEM's 4 were counted in advance. The chatbot added words
  that are not in the original on 46 of the 85 pages in whole files, ReadableSTEM on 1
  ([eval-whole-pages.md](eval-whole-pages.md)).
- **Equations alone** were measured on 26 documents it had not seen (registered before the
  run; version 0.5.9, November 4, 2026; 1,715 equations). 0.79 of equations came out exactly
  right end to end. Scored by how a screen reader reads them, 0.840 against 0.836 for a
  general chatbot: no difference the test can detect. How many of its wrong equations pass
  without a decision is being scored again, so no figure is given. Earlier test (version 0.4.0): headings F1 0.96; a model judged 97% of figure descriptions acceptable.
  Chemistry is the weakest area. The tool accepts what its checks pass without a person
  looking; the review record lists those parts.
- **Scanned and handwritten pages** convert only when the instructor checks "Convert scanned or
  handwritten pages" (a server setting). Nothing in the PDF can confirm what was read, and ReadableSTEM
  asks only about the parts it is unsure of, so the instructor must compare each such page with
  the original, which stays in the file. In December 2026 a serious error was confirmed on 4 of 40
  hard pages (95% interval 3% to 24%). An earlier version got about 2 in 3 equations exactly right on
  nine real papers made into scans, and 0.57 on 24 held-out pages of handwriting.
  Otherwise such pages stay pictures marked "Not converted".
- **Other limits** are on the Accuracy and limits page.
- **Files:** PDF, and a LaTeX file or project zip. Word and PowerPoint need LibreOffice on the
  server; readablestem.com has none. Limits: see Accuracy and limits.
- **Checks look at structure, not meaning:** language, title, headings, lists, tables, links
  and image alt attributes. Nobody has tested the output by listening with NVDA, JAWS or
  VoiceOver, and it has not been tried in a live course site.
- **No published conformance report.** No VPAT or accessibility conformance report for the web
  application is published yet (draft: [acr/](acr/)); no independent security test.
  The application was reviewed against a checklist (`docs/security.md`); automated tests walk
  every page by keyboard and run axe-core.
- **Support.** Built and maintained by Harish Manoharan, with no support contract. The code is
  open source (MIT); the hosted service is offered under AGPL-3.0 terms because it links
  PyMuPDF (see Terms).

## Where to read more

`docs/security.md`, `docs/web.md`, `docs/output.md`, `docs/eval.md` and the site's Privacy,
Terms and Accuracy and limits pages.
