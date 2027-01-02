# Changelog

## After pipeline 0.5.46

- Up to four short documents convert at once, not two, so a queue of short files is done sooner: ten files of 1 to 10
  pages in 83 seconds on average, where it took 135. A third and a fourth start only while all of them together read at most
  32 pages at once and the money and the memory for all are free, so it helps most early in the day. No spending limit
  changed, and no more model requests are out at once than before (32), now also when a file misbehaves. A long document
  still has at most short ones beside it, and a LaTeX file at most one. `CONVERSIONS_AT_ONCE=2` goes back.
- An upload over 4 MB is sent in pieces, so it arrives over a slow or breaking line. The host ends an upload that takes
  more than five minutes, so an 80 MB file at 1.6 Mbit/s never arrived, and after a break the whole file had to be sent
  again. The page now goes on where the line broke, for up to 10 minutes, and says how much has arrived and about how
  long the rest takes. Without JavaScript an upload works as before.
- In a LaTeX document the headings, figures and tables show their numbers, as in its PDF (“2 Results”, “Figure 3: …”).
  LaTeXML had them, but the page left them out and nothing said so, while the text went on saying “see Section 2”. The
  exports have them too, and “Figure 3” typed in the text now links to its figure. A number that a person types into a
  heading takes the place of LaTeX's. A figure continued with `\ContinuedFloat` keeps its number.
- An equation of several lines under one number (`aligned` inside `equation`) shows that number, and so does a `\tag` inside
  `\[ … \]`. Both were lost, although the text refers to them. Two equations on one line of an `align` stay apart. “x = 1
  y = 2” was run together as “x = 1y = 2”.
- `\today` in a LaTeX document is the day it is converted. Every such page said January 1, 1970.
- Papers that use REVTeX, `elsarticle`, `llncs` or `jheppub` number their subsections, equations, tables and appendices as
  in their PDF (“II A”, “Table IV”, “(A1)”, “(2.3)”). They had the numbers of LaTeX's `article`, also where the text refers
  to them.
- Papers in REVTeX 4 and 4.1, `jheppub` and `acmart` cite by number (“[12]”), as in their PDF. They had author and year,
  often with the name twice (“Smith Smith (1960)”), or the author's private key for the work (“smith:1960a”). A number or
  citation style that the author sets after the class stays.
- A LaTeX document converts when it uses a colour name of `dvipsnames` (“ForestGreen”). Each one stopped the conversion,
  because LaTeXML was not given the file with the names.
- Equation numbers in LaTeX documents are those of the PDF in three more cases. The rows of an `array` inside `align`,
  `gather` or `eqnarray` were counted as equations, so every later number was too high. In `align` and `eqnarray` a label
  in a row without a number belongs to the next numbered row; a reference to it showed the number of the section. A `\tag`
  or `\nonumber` was lost in a `multline`, and in an `equation` of a REVTeX 4.2 document.
- A long formula in a table cell of a LaTeX document no longer shows a `%` in the middle.
- What `\phantom` holds in the text or a table of a LaTeX document is not on the page, as it is not in the PDF.
  `3.1\phantom{0}` read 3.10.
- In a LaTeX document a reference to an item of a list inside a list goes to that item. It went to the item around it.
- LaTeX documents with algorithms convert (`algorithm` with `algorithmic` or `algpseudocode`). Each one stopped the
  conversion. The title and its number, the line numbers and the depth of each line are those of the PDF, and a
  reference to a line goes to it. A command of the package that is not read still stops the conversion and is named;
  so do `\listofalgorithms` and a step that the author sets in by hand (`\State \quad`).
- LaTeX documents with boxes of `tcolorbox` convert: the title, the number and the words of a box, in the order of the
  PDF, also in kinds of box that the author made. How a box looks is left out. An option that may print words of its own
  stops the conversion.
- So do those with boxes of `mdframed`.
- A LaTeX document that loads `tikz`, `pgf`, `pgfplots` or `tikz-cd` converts. Each drawing is a figure with its
  caption and number that says no picture is shown, and the person is asked to describe it. In a line of text the words
  “(picture below)” stand in its place. A drawing inside a formula, one made with `\tikz` in a line, and one that holds a
  label, a list or a paragraph box or changes a counter still stop the conversion.
- A LaTeX project that loads `csquotes` is no longer refused at upload. Many load it and never use it. `\enquote`,
  `\MakeOuterQuote` and `displayquote` give the quotation marks of American or British English; a document in another
  language that uses them stops.
- The reference list of a LaTeX document shows the mark of each entry (“[12]”, “[ABC12]”). The text cited “[12]”, but no
  entry said which one it was. Other lists have their marks too: a letter or word that the author put in place of a bullet
  (“a)”), and the numbers of a list in a `\parbox`. All exports and Listen have them. PDFs had them before.
- In a LaTeX document everything an item of a list holds stays in it: its second paragraph, displayed formulas, tables,
  code, pictures and lists, also under a term of a `description`. The list ended at such a block, and the items after it
  were another list, sometimes at another depth. Two lists in a row are two lists, also with a formula between them.
- In a LaTeX document a term of a `description` that is followed at once by a theorem or a proof is on the page. It was
  lost, and nothing said so. The title of a theorem that opens with another theorem or a proof was lost too.
- A LaTeX project whose commands or theorems are in a class or style file of its own converts when LaTeXML can read that
  file. Such a file was never read, so the first of its commands in the text stopped the conversion. A project that
  converts without its file comes out as before. One that still stops names the command or package that is the cause, also
  when it is in the project's own file. A project that uses a `\maketitle`, `\author`, `abstract` or the like of its own
  still stops, because the page would lack what only its version prints.
- A figure or table turned sideways in a LaTeX document (`sidewaysfigure`, `sidewaystable`) has its caption. It was
  missing, and the person was asked about words that had not been read.
- A figure or table with several captions in a LaTeX document keeps all of them, each at its own picture. Only the last
  was kept, at the first picture, and nothing said that the others were gone.
- In a LaTeX document the words of a footnote or a picture that stands inside another one are written once. They were
  repeated.
- In a LaTeX document the words beside a drawing (`picture`, `pspicture`, `\rput`) that holds a formula or a paragraph box
  are on the page, with “(text of a drawing below)” where it stood, and all the drawing's words follow. They were left
  out, and nothing said so. Where such a drawing is a figure, its picture lacks the formulas, boxes and images placed in
  it: they are now counted with what could not be read, and the person is told.
- In a LaTeX document a picture in a cell of a `table` float is a figure after the table, as the cell says. It was left out.
  Where a `tabular` sets the pictures of a figure side by side, its cells say “(picture above)”, because the pictures come
  first. They said “below”. Such a `tabular` with no words of its own is no longer written as a table. The caption of a
  figure with no picture no longer goes to a picture of the float before it.
- In a LaTeX document an address, an email or a note beside an author's name is kept when it has a footnote in it. It was
  left out, and nothing said so.
- More LaTeX documents with an algorithm inside another algorithm (`algpseudocode`) convert.
- A LaTeX document that loads `hyperref` through `bookmark` converts. `\hypersetup` or `\href` stopped it.
- LaTeX documents that are already converted stay as they are. A new version of the file has all of this.
- A title, a problem report, a new course, a course name and a symbol with its note stay in the browser tab until they are
  saved, as review decisions do. Before, they were lost when the sign-in had ended, a limit was reached or the person
  looked at another page first. Only the same account sees them, which now holds for review decisions too. A title, course
  name or symbol that was changed in another tab meanwhile is shown before it is replaced. The privacy page says what is
  kept.
- A LaTeX file in another encoding than UTF-8 no longer loses its letters without a word (“Café” became “Caf”). The
  conversion stops and names the file and the line. Verbatim text, code listings and bibliography files are checked too. A
  letter in a comment does not count.
- A stopped LaTeX or Word file gives its true reason. A stray `^` was called an unclosed brace, and a Word file got the
  words for LaTeX, because the converting process passed on only the names of a class or package. Memory that ran out is
  said as memory, and a document class that cannot be read is named before the errors that follow from it.
- A Word file with a raised digit typed as a character (`²`) between two element symbols in an equation converts. The
  conversion failed. A PDF page with one was left as a picture.
- Three more kinds of LaTeX project convert: one whose class options begin on their own line (REVTeX), one with
  `\UseRawInputEncoding`, and one with a term that ends in an emphasised colon, which failed the whole document. Bold words
  or a link that end a paragraph with a space inside keep their mark.
- The references of a LaTeX project keep the order, numbers and wording of its PDF when the project holds the compiled
  list (the `.bbl` file) and that list has every work the text cites. LaTeXML made a list of its own from the `.bib`
  file, so “[7]” could be another work on the page than in the PDF, and nothing said so. A numbered list now also shows
  the numbers the text cites. Some had the authors and the year instead. The `.bib` file is then not read, which on a
  long paper could use up the memory. When LaTeXML cannot read the compiled list, it makes its own as before.
- A LaTeX or Word file that cannot be converted gives its pages back the same day, so that the PDF the message asks for can
  still be uploaded. A LaTeX project of 60 pages that stopped on an unsupported package used 60 pages of the day, and its
  PDF used them again. A file that ran out of time or memory, or took over two minutes, still counts, because the daily
  pages limit how often one can be started.
- A file of up to 1,000 pages is kept so that its pages can be chosen. The limit was 500, which refused whole textbooks. A
  file over 100 pages is also checked in seconds. Its scanned pages were counted twice, once for the whole file, where
  nothing used the number, and that took up to the 30 seconds an upload has. The parts are checked and counted as before.
- A long file with many small pictures on its pages is checked sooner after its pages are chosen: in one such file, 100 pages
  took 8 seconds in place of 18. The search for words hidden under a cover marks all of a page's places at once. Before, it
  marked them one by one, and each took longer the more pages had been read. What it finds is the same.
- A zip of a whole LaTeX project folder is taken when it also holds a license, a `.gitignore`, a Makefile or another file
  that the document does not use. Those files are left out. One such file refused the whole project before. A project whose
  source reads a file of a kind that cannot be read, such as an `.eps` picture, is still refused.
- What a reviewer typed stays in the browser tab until it is saved, also after a save that was refused and after “Reload this
  page”. The words of a paragraph, the lines of its split and the edges of a missing picture each keep their own text, and
  the edges only on their page. Before, these were lost or turned up in the wrong place.
- In the Word file a table's columns fit their words. All columns had one width, and LibreOffice broke words and numbers
  that were wider (“10:0” and “0”). A table with more words than the page is wide still breaks some, the longest first. A
  Word file that was already downloaded or kept stays as it is.
- In Firefox's dark mode the bars for answered questions and for a conversion show how far they are. The empty part was
  as pale as the filled part, so a review with nothing answered looked finished.
- When the model service does not answer for the last check of a page or for the closer look at a figure, the document
  page, the record and its CSV say which pages and how many figures, and to compare them with the original. Before, only
  an optional note on the item said so. The document is finished as before and can be downloaded and shared.
- In a new version whose pages moved, a corrected paragraph and an answered heading or paragraph stay on the right page
  where several pages say the same words (“Answer”, “Exercises”). The words around them decide first, and then the page
  number. Numbered labels (“Problem 2”) that change with the pages can still mislead it, as before.
- In the Word file a degree sign in a formula is a degree sign. It was a raised ring on an empty place, which LibreOffice
  shows as an empty box and a screen reader can read as “composed with”. A Word file that was already downloaded or kept
  stays as it is.
- In the Word file the name of a table whose caption has a formula says the formula in words, as the web page does. It held
  TeX code (`a^{2}`), which a screen reader reads out. A Word file that was already downloaded or kept stays as it is.
- The first Word file of a document is ready in about half the time: in 0.9 s instead of 1.7 s for a document of 30 pages,
  and in 2.9 s instead of 5.8 s for one of 100 pages. Its formulas are written beside its text, and its pictures go in as
  they are. What the file says and shows is the same.
- The first Canvas file and the first course cartridge of a document are ready sooner. The Canvas file with a course number
  takes 0.2 to 0.6 s instead of 0.6 to 1.4 s for a document of 30 pages, and 0.6 to 2.0 s instead of 2.2 to 4.9 s for one
  of 100 pages: a style is worked out once for each kind of element, and the page is read faster. The files are the same.
- Signing in again leads back to the page a form was on, not only for a review answer. If somebody is
  signed in again by then, the page about the expired form has a link back to it.
- An update of the server in the last seconds of a new version no longer drops the answers to formulas inside a line. The
  next server does that last step again from the replies it already has, at no cost.
- On a phone, and at 400% zoom, a student file no longer slides sideways as a whole where a formula stands in a list, a
  definition or a figure's description, or where a wide table holds handwriting. The formula or the table slides in its
  own box, as others did. Files already made are made again; nothing is converted again. Render 23.
- In the Word file a paragraph, a list item or a table cell in another language keeps its language, so a screen reader can
  read it in that language's voice. Only a phrase inside a sentence did. A Word file that was already downloaded or kept
  stays as it is.
- On paper, an equation that is too wide for the page now says so. Before, 97 of 2,969 equations in 1,071 stored
  results lost their end in Chrome and nothing said it; now none (in Firefox 5, before 120). Fewer are cut at all (58,
  before 118), because more of them are made smaller, never under 70%. The note is shorter: “Cut off here. It is complete
  on the web page.”
- The review says when the document and its answers will be deleted, under the question while some are open, with “Keep for
  7 days” beside it. Only the owner sees it. The time itself has not changed.
- “Next document that needs you” at the end of a review also leads to documents shared with the person to review, after
  their own. A colleague who reviews a whole course goes from one document to the next without going back to the list.
- Back to My documents from a document names the chosen file again, not an upload that is over.
- “Convert it again” and “Try again” keep a person's corrections of equations inside a line, and the words they changed
  in a paragraph with such an equation. On pages that are read whole these were lost, and nothing said so. The same
  holds for the same file uploaded as a new version. Where the tool now reads another formula in that place it asks
  again.
- The document page says which changes made by hand were not kept when a document is converted again, also after “Convert
  the missing items”: a change on a page that had not been read yet is lost when the page then reads differently.
- Changes made by hand stay on their items when a document is converted again and a page then has more or fewer
  blocks. Before, the next conversion after that could drop changed words, headings and quotations without saying so,
  the review record named the wrong items, and Undo could change another item. A document that was already renumbered
  this way before this version can still lose such a change once more.
- A paragraph or list item whose words the page reader was unsure of is not asked about again once it is answered,
  neither after “Convert it again” nor for the same file nor in a new version. Before, each of these answers was lost
  and nothing said so. Another doubt, another question, other words or a changed picture ask again, and the document
  page says so.
- An item that a person accepted, such as an equation or a table, asks again where the page reader has another doubt
  about it now, and so does a heading or table they changed (the change stays). Before, the new doubt was not shown.
  The document page says so, also after “Convert it again”.
- In a new version, answers to formulas inside a line are kept on every page that looks exactly the same in both files,
  also where its number moved. Before, they were asked again on every page.
- When the database goes away while a document converted again is stored, the second try starts from the conversion as
  it was made. It could call changes lost that were kept.
- The page of several uploaded files names the first one that stopped and links to it, also while others still convert or
  need review. With the keyboard it is 8 Tab presses away; the last of 30 files took 67.
- On a phone, and with the page made larger, the line that says what was changed or undone is in view again after an edit in
  the review. It was above the window.
- “Change the words” on a question about a paragraph opens the field of its words, and saving them leads back to the
  question, or on to the next one when the words answered it. With the keyboard that is 9 key presses, not 33. The key E
  does the same.
- On the site, a LaTeX file of up to 5 pages no longer waits until the PDF in front of it is done, and nobody waits
  behind the LaTeX file for that: it converts beside the PDF. One LaTeX file converts at a time, and a longer one alone.
- PDFs sent together with a LaTeX file are checked as fast as PDFs alone, and a choice of far too many files is refused
  for their number, no longer as an upload that “did not arrive complete”.
- The first look at a draft after an answer or a correction takes a third of the time (100 pages: 2.4 to 0.8 s on the
  server). It also made the student file, which nobody sees while questions are open. That file is now made once the
  last question is answered, or when somebody asks for something that needs it.
- The next question of a long document appears a little sooner (100 pages: 320 to 235 ms on the server). The names of all
  its items were made again for each line of the page that holds an equation.
- After an answer in the review of a long document, the next question comes sooner, and so it does after Undo: with a
  connection's round trip of 100 ms, in about 0.5 seconds at 77 pages, where it took 0.65, and in 0.9 at 156 pages, where
  it took 1.3. The server works half as long for it, so several people who answer at once wait less for each other. What an
  answer stores and what the pages show are the same as before. Short documents were quick already and stay so.
- In a long document, a change to a line (its words, a heading, a quotation, a split, left out or put back) is stored in
  less time: on our test machine 0.46 seconds at 100 pages, where it took 0.67. What is stored is the same.
- A document converted before an update that changed how equations are read aloud is as quick to review and open as a new
  one. The first answer now saves the new readings. Before, every question, draft and opening of its page made them all
  again: with 1,100 equations on 100 pages the next question came after 2.8 seconds on the server and now comes after 0.5.
  What the pages say is the same, and a reading that a person wrote stays as it is.
- After an answer, the next question's picture from the PDF comes sooner in Chrome and Edge: in a document of 5 pages, with a
  connection's round trip of 100 ms, in about 0.55 seconds, where it took 0.73, and on a slow line (1.5 Mbit/s) in 0.7 to
  1.3, where it took 2.1. The server starts on it when the answer is stored, not when the browser asks. When several people
  answer at once, a picture that is ready no longer waits for the drawings of others.
- Headings in a PDF with bookmarks of two or more levels have the levels that the bookmarks state. The page reader sees one
  page at a time, so a subsection that opened a page could be written at the level of a section, and a person who moves by
  headings got a wrong structure. Bookmarks that do not agree with the pages are not used. A part of a PDF keeps the levels
  of its bookmarks: they were wrong when the part began in the middle of a chapter.
- The job page opens sooner after an answer or a draft while questions are open (100 pages: 1.8 to 0.4 s on the server).
  It made the student file only to list its structure checks. It now lists those of the last file made, says that they
  are from before the latest changes, and has a link that runs them now. It also opens when that file cannot be made.
- While questions are open, a title, a contact line or a language is saved without making the student file, which nobody is
  given before the last answer: on our test machine the page of a 77-page document is back in 0.3 to 0.8 seconds, where it
  took 1.6 to 1.9. The draft has the change at once.
- A contact line such as `compliance@example.edu` no longer fails a structure check. The check looks for claims in the words
  that the app adds to a page, and read the person's address and the words of a transcriber's note as such.
- A finished document's page no longer waits for the student file after a new title, contact line, language or read-through.
  On our test machine, with a connection's round trip of 100 ms, the page of a 77-page document is back in 0.5 to 1.4
  seconds, where it took 1.6 to 3.8. The file is made as soon as that page is sent, and also once the last question is
  answered, so the document's page that follows is there in 0.3 to 0.5 seconds (77 pages: it took 1.5 to 3.6). A download
  that is asked for meanwhile waits for the new file: nobody is given the one from before the change. For that moment the
  page lists the structure checks of the last file, says so, and has a link that runs them now.
  When several people finish within seconds of each other, the files of all but the first are made when asked for.
- After a new title, or the last answer, the student file is made with about 40% less server work. On our test machine a
  download right after a new title takes 0.7 seconds at 77 pages with 45 pictures, where it took 1.2, and 1.4 with about
  300 pictures, where it took 2. The structure checks read the page once, not twice, and take a third of the time. The
  file and its checks are the same. The first file of a document still waits mostly for its pictures.
- Documents that wait for the next day's money can be kept for 7 days. The time to be deleted runs from the upload, a day
  for most, while a new account's money converts about 14 pages a day: of ten documents of 8 pages, six were deleted before
  their turn, and nothing on their pages said that this could happen first. The page of the upload and of each such
  document now says so and offers “Keep for 7 days”, on the upload's page for all of them at once.
- Stored files and pictures come from the database as bytes. They came as hex text, twice the size and about three times
  the time: a picture on the review page of a 17 MB scan took 327 ms and takes 208.
- From January 8, 2027 (UTC) a document uploaded from that day on keeps its 24 hours while it waits for its turn or for the
  next day's money. It has them from the moment it is converted, or its conversion stops. One that still waits 7 days after
  its upload is deleted. A time that a person chose does not change, and neither do documents uploaded before. The
  privacy page states the change until then, and the pages that say “24 hours” say it from that day.
- When the database restarts or drops a connection during a conversion, the pages being read at that moment are read all
  the same, and answers that were paid for are kept and counted. A break of 5 seconds left 14 of 20 pages as pictures.
- A form sent again after the server or the database stopped in the middle is answered in at most 40 seconds, with a
  notice to check whether it was saved. The person waited five minutes and was told that the first click was still being
  saved. An upload of several files that was cut off this way no longer stores its first files a second time.
- “Keep as picture” is offered only where a picture of the original is stored. An equation inside a line has none, and
  the choice left “(equation not converted)” in the student file, while the notice said that a picture was kept.
  “Convert it again” brings such an equation back and asks about it. An equation of a LaTeX or Word document no longer
  offers a description in words, which reached no file.
- A document that was canceled and is converted again counts its pages once. Canceled on a later day than its upload, it
  counted them twice, and the notice said that nothing was counted when it was.
- The web process checks what a conversion sends it in little memory. The check ends at the first wrong item, and a
  message with more than 1 million lists and objects is refused before it is read, as one over 64 MB was. Documents
  dense with formulas or tables stay under that.
- The admin page opens about twice as fast on a service with a long history: on our test machine, with 1.2 million usage
  events of 36,000 accounts, 8.5 to 3.9 seconds. The database counts the usage tables now. Every event was read into the
  web process, which took several hundred MB and held up the other pages until it was done. The numbers are the same.
- A short file waits less often for a long one when part of the day's money is spent. With $4 of $10 spent, one page
  behind a 30-page file is ready in 20 seconds, where it took 170. Files used to wait until all that their calls might
  reserve at one moment was free, which is two to four times what they cost. Now each needs what its pages may cost,
  and a call that does not fit beside another file's waits for it. Two files of one or two pages from one new account
  can convert together while little of its money is spent; they never did. No spending limit changed. Behind a file of
  100 pages the wait is as long as before once $4 is spent.
- A LaTeX file of 6 to 20 pages no longer waits until the PDF before it is converted, and those behind it wait only for
  it. Ten pages of LaTeX behind a PDF of 30 pages are ready in 14 seconds, where it took 164, and a short PDF behind both
  in 31, where it took 181. The server needs four processors for that; with fewer such a file still converts alone. A
  longer one still waits for a PDF of more than 20 pages, but others may now pass it. Two LaTeX files still convert one
  after the other, and a Word file read directly still converts alone.
- A LaTeX file that runs out of its two minutes while another document converts is converted once more with nothing beside
  it. It used to fail.
- “Shrink large pictures first” saves the pictures sharper than 200 dpi at 200, or at 150 if the part would still be too
  large, and leaves the rest of the file alone. A hundred scanned pages at 300 dpi take 5 to 30 seconds, where they took
  40 to 55, and get smaller, which they did not. Plot
  markers keep their colour, no text is lost, and a picture used several times stays sharp. Of the lossless pictures
  below 200 dpi only those that JPEG makes less than half as large, such as photographs, are turned into one, so a file
  full of screenshots can stay larger than before.
- Files with plots from matplotlib and other Type 3 fonts can be shrunk. Their check never came to an end, so after half
  a minute the part was refused as too slow, however often it was tried.
- Cutting out a tall picture takes less work when one of its edges runs through a line of text that is not its own. Most
  pictures were quick already. The pictures are the same.
- Pages with much on them, and tagged files with many headings, are read with less work and the same result. So are Word
  files with many pictures and captions, where Word files are switched on.
- A large file cut into parts starts sooner. The parts were cut out and checked one after another; on a server with six
  processors or more it is now up to five at once. Ten chapters of an 82 MB book take 4 seconds, where they took 12.
  The files of one upload are checked the same way, so 28 files take 4 seconds, not 6. The parts and their order are the
  same. A smaller server works as before, and so do parts with “Shrink large pictures first”.
- A passage in another language stays marked when the person sets the document's language. Tamil or Norwegian in an English
  document lost its mark, also when English was only confirmed, so a screen reader read it in the English voice. A
  passage that the page reader marked now keeps its language, unless that is the language chosen. When a person types
  new words that are clearly in another language, the mark of the old words goes.
- A zip holds every document that is ready. It stopped at 25 documents, 10 as Word files, or 80 MB, and the newest were
  taken each time. “Download everything” did too, also on the page that deletes the account, where nothing said so
  before the download. The zip now arrives as it is made: with 26 documents of 15 to 41 pages it begins after 3
  seconds, where it took 37, and the server needs less memory for it. The browser no longer shows how much is left. If
  something fails on the way, or the account is deleted meanwhile, the browser says that the download failed. `contents.txt`
  counts the documents that were deleted while the zip was made.
- A file over 100 pages is converted in parts, and the parts are joined afterwards. The joined pages are now drawn once for
  HTML, Word and EPUB, not again for each: with 317 pages the EPUB after the HTML takes 3 seconds, where it took 10, and Word 13,
  where it took 20. Links pressed together wait for the same pages. The files are the same as before.
- A file over 100 pages is converted in parts and joined afterwards. The joined file now takes its pictures from the files
  of the parts, where each was already prepared for the page, and prepares only the others: on our test machine the first
  joined file of 160 pages with 317 pictures comes in 3 seconds, where it took 12, and one of 317 pages in 6, where it
  took 15. The file is the same as before, byte for byte.
- The joined file of a document over 100 pages comes at once when it is taken again and no part has changed: on our test
  machine in 0.08 seconds for 300 pages, where it took 0.45. The page that lists the parts opens in 0.01 seconds, where it
  took 0.24 for 300 pages and 0.9 for 1,000. Documents converted before this release get the faster list with their next
  change or the next version of the converter. The files are the same as before.
- The pages say beforehand that a long document gets no page to paste into Canvas. A Canvas page holds about 500 KB, often
  20 to 40 pages of a PDF, and only the README in the zip said so, after the download. That README also told people to
  download the zip again for a page that it cannot have.
- A course with a long list of symbols says how many of them go to the model (about 10 to 24), and the document's page says how
  many went. It said “Read with 40 symbols” for a list of which the model got the first 17. What is sent is unchanged.
- The account page names the file types in “Download everything”: HTML, Word and EPUB. It said “every format”.
- The first look at a converted document with many formulas is quicker: on our test machine, 77 pages with 1,284 equations
  show their draft in 0.9 seconds, where it took 1.8, and one page with 233 in 0.15, where it took 0.5. The files are the
  same as before. A text with hundreds of opening brackets in an equation no longer stops a page from being checked.
- The first look at a draft within five minutes of its conversion is quicker again when it holds many formulas: on our test
  machine one paper of 50 pages shows it in 0.2 seconds, where it took about 2. The formulas written for the finished page
  are kept in memory for the draft. The pages are the same.
- A list inside another list after `min` or `max` is put into words in less time. The words are the same.
- Formulas with many levels are read aloud faster, and pages with such formulas are written faster. The words and the
  pages are the same, and ordinary documents take as long as before.
- Long documents take less time to convert, and their questions open sooner in review. What is shown and stored is the
  same, and ordinary documents take as long as before.
- Back to a help page, a guide, or the pricing, security or offices page shows it at once in Firefox and Safari for
  somebody who is not signed in. The browser asked for the whole page again, which took a round trip to the server.
  A page opened through a link is still asked about each time, so a change shows at once.
- For somebody who is not signed in, the demo, the guides and the help pages open sooner from a link. On a line with a
  round trip of 100 ms a help page shows in about 0.04 seconds in Chrome and Edge, where it took 0.15, because the page is
  fetched while the mouse rests on its link. Safari fetches it when the button goes down and gains less; Firefox does
  neither. Nothing is fetched ahead for a signed-in person, because their pages could then be shown old.
- The page of a finished document with many formulas opens about twice as fast, and so does its review record: on our test
  machine, 77 pages with 797 equations take 0.25 seconds, where they took 0.54, and 20 pages with 240 take 0.09, where
  they took 0.17. The pages are the same as before.
- “Listen as a student” opens sooner the first time for a long document with many pictures: on our test machine in 1.5
  seconds at 100 pages, where it took 2.4, and in 0.6 at 30 pages, where it took 1.0. What it says is the same.
- The first look at a document after an update that changed how pages are written is quicker. Its pictures are taken from
  the file that is stored, not prepared again: on our test machine a document of 10 pages opens in 0.2 seconds, where it
  took 1.7, and one of 30 pages with many pictures in 0.9, where it took 5. The page is the same as before.
- Handwritten notes saved as pen strokes take less processor time to convert, most of them a third to a half less, with
  the same result: on our test machine 6 pages take 18 seconds of it, where they took 30. The text of a page that holds
  none was read some 35 times, and each time the page's thousands of strokes were gone through. Any page is also
  converted with a little less work, since the picture sent to be read is not decoded again to look up its kept answer.

## Pipeline 0.5.46, render 22, speech 13 (2026-12-30): one way to read a page, and one review screen

- **Every page of a PDF is read the same way,** typed, scanned, handwritten or only a drawing. There is no box to
  check for scans, no file held for a question and no “Read the pages” button.
- Scanned pages that lie on their side or upside down are turned upright before they are read.
- A file with many photographs is no longer refused as having “a picture that is too large”. Before the
  pages are read, its pictures are decoded only where two of the same size on a page have to be told apart.
- A page whose only words stand in its margin is read. It was taken for a blank one when other pages start the same way.
  Where that is only a running head, the page is an empty one and asks nothing.
- Up to 16 pages of a document are read at a time, not 8, also on a new account, which had at most four. A 50-page file
  takes about four minutes.
- The check of every finished page against its picture costs 1.2 cents a page, not 1.8, and finds as much: 27 of 35
  known faults, and nothing on 36 pages without one. When it finds more than it can list, a note says so.
- When the AI service is away for minutes, a document waits for it, up to about ten minutes and never past its own
  time limit, and its page says that the service is slow. It lost pages after one minute. No other document is started
  meanwhile. `convert` waits too and says so on the terminal.
- “Try again” and “Convert it again” ask the model only what it has not answered for the document yet, also after a new
  version of the site.
- **One review screen.** The list view is gone, and what only it did is on the screen: “All items” lists every item and
  page with its state, and “Details” has what the checks found. Addresses of the old list lead to the same item.
  LaTeX and Word documents use the same screen.
- “Accept many equations”, “Accept many figures”, “Accept all … tables with no problem found”, the Symbols screen and
  the card for a heading that repeats are gone: a document has a handful of questions now. Answers given that way stay.
- Going back to an item and choosing another answer saves it. It was taken for a second click on the first one.
- You are no longer asked about an exam in a file without a described figure, nor about a language that was detected, and
  the page reader's notes are no longer things to do, except values estimated from a chart.
- The check of a typed page against the file's own text also sees a sign or number changed at the start or the end of a
  line (“-5” read as “5”) or in a table, and pages that lie sideways. When neither check of a page could be made, you
  are asked to compare it with the original.
- A correct edit of an equation inside a list item or a paragraph is no longer refused, and “could not be checked
  automatically” is no longer said of an equation on a page with its own text.
- Listen reads the bonds of a formula in a reaction as bonds: “C H 2 double bond C H 2”, not “equals”.
- A table that goes on over a page break has its column headers on every page again, and the later part is named
  “…, continued”.
- On a phone a figure wider than the screen is shown whole. Tapping it, or reaching it with the Tab key, shows it full
  size.
- A finished document names a table with no headers above the download and links to it.
- A page is no longer said to have been read from a picture because of a drawing or a little ink on it, which made some
  files several times larger. A page kept as a picture shows its typed words as the file stores them.
- Word export: a binomial coefficient is no longer a fraction with a line, and the lines inside a matrix and the numbers
  in front of a nuclide are kept.
- Word files: headings, quotations, code, definitions and tables inside a table cell or a note are read, and the count of
  words not read includes every word that is not on the page.
- Word and LaTeX files: words beside a formula in a table cell keep their signs. “25% off $80” lost the % and the $.
- A document stopped by the day's limit can be continued on as many days as it needs, keeps the edits made by hand, and
  says that the account's own limit was reached.
- One wrong file among several no longer stops the others, and the next step after several files is the one that waits
  for its pages.
- Today's pages are one number everywhere. The page for accessibility offices states the limit.
- From 2027-01-04 the answers about equations, figures and tables stay with a finished document until it is deleted, like
  those about its pages. The privacy page says so.

For people who run the project:

- `FEATURE_PAGE_READER`, `PAGE_READER_SCANS` or `PAGE_READER_TYPED_PAGES` set to false refuses to start: PDFs are read by
  the page reader and need a Claude model. `FEATURE_IMAGE_PAGES=false` still leaves scans unread.
- The layout analysis, its table search, the table model, the page order step, the older pass over scans and the steps
  that repaired their boxes are deleted. `pymupdf-layout` and `onnxruntime` are not installed, no model file is
  downloaded, and an installation is about 145 MB smaller. Documents they converted open as before.
- The OpenAI route is removed. `MODEL_PROVIDER=openai` refuses to start and says what to set.
- These settings are no longer read and can be removed: `OPENAI_API_KEY`, `MAIN_MODEL`, `CHEAP_MODEL`,
  `TABLE_SEARCH_UNLIMITED`, `PRELOAD_TABLE_MODELS`, `TABLE_MODEL_DIR`, `ANTHROPIC_EFFORT_IMAGE_PAGES`,
  `page_order` and `table` in `ANTHROPIC_STEP_MODELS`, and every `IMAGE_PAGES_…` setting but the two spending limits
  (`IMAGE_PAGES_USD_PER_PAGE`, `IMAGE_PAGES_MAX_USD_PER_JOB`).
- `readablestem eval` keeps one command, `eval burden`, the replay CI holds a pull request to. The evals of single steps,
  the `gold` commands, `make reproduce` and `make table-model` are gone; the tag `evals-component-2026-12` has them.
  `make fuzz-tables` is `make fuzz-pdf`.
- An upload that did not fit what a person or the service may store is logged as `upload_rejected` once, not twice.

## Pipeline 0.5.45, render 21, speech 12 (2026-12-28): whole files read from start to end

- The lines of one worked equation are “line 1, line 2”, no longer “row 1, row 2”, so a derivation does not
  sound like a table.
- The inverse of a function, f⁻¹ or (g∘f)⁻¹, is “superscript minus 1”, not a power. The step number of a
  scheme that also has step n + 1 is a label too, and the 5 in the atomic term 5²S₁⸝₂ is not squared.
- ΔG° and ΔH° are “standard”, and every pair of arrows between the two sides of a reaction is an “equilibrium
  arrow”.
- Listen says where a list inside a list ends when the outer list goes on.
- The box after a displayed formula that ends a proof is “end of proof”, not “square”, and ↯ is
  “contradiction”.
- Listen reads every row of a table. It stopped after eight.
- Questions with an answer written under each are one list (“List, 3 items”), where the answers cut it into
  lists of one.
- On a scanned page with handwriting, a line of garbled letters from an OCR program is no longer put into the
  text, and the review page says so. Lines of words still are.
- The words before handwriting and after it are shorter: “Handwritten:” and “Printed:”.
- In a table with no headers, a row that is mostly blank says which column each filled cell stands in.
- After a release that changes the student page, the first person to open an earlier document no longer waits while its
  file is made again: from ten minutes after its start the server makes these files when it has nothing else to do. A
  100-page file opens in 0.2 seconds, not 2.5.
- After a release, My documents opens at once also for somebody with many documents: what it says of each is made
  again beforehand, from one minute after the server's start, when there is nothing else to do. With 38 documents
  the first view takes under 0.05 seconds, not 1.8.
- A page with a heat map or another drawing of thousands of filled shapes is laid out in about a second, not in
  sixteen (10,000 shapes).
- A page that is one large table with a border round each cell, as a printed spreadsheet has, converts two to six
  times faster, and a drawing of thousands of shapes over each other is laid out in seconds.
- Several PDFs in one upload, or two people uploading at once, are checked about twice as fast, and each
  conversion takes about a second less: the image now carries Python's own library compiled.
- A page whose reading holds nothing is asked again, and no longer stops the whole document.
- From 4 January 2027, pages that are the same as in another document you still have here are not read again, so a
  corrected version is read only on the pages that changed. The very same file, uploaded again
  while the first is still here, is read afresh.
- On the site, a document that was converting while the site was updated costs what its pages cost. What was set aside
  for the pages being read at that moment used to stay on the document as spent, and those pages were read and
  paid for twice, so a long document could reach its limit before its last pages. An answer that has not come
  when the new server reaches its page, or 25 seconds after the update, is still asked for again.
- On the site, a document of many large phone photographs no longer loses pages. Where a page was saved at one point a
  pixel, some were kept only as pictures (“could not be read this time”), because several were drawn at once and memory
  ran out. On the command line, `convert` needs much less memory for such a file.
- On the command line, `readablestem --help`, `--version` and the help of each command answer in about 0.1 seconds,
  not 1.5, and `users`, `export` and `convert` start 0.4 to 0.7 seconds sooner.
- On the command line, `convert` keeps the model's answers on your machine for 7 days: the same file again, a file
  with one page changed or a run stopped with Ctrl+C pays only for what is missing. `--fresh` asks for everything
  again.

## Pipeline 0.5.44, render 20, speech 11 (2026-12-28): problems to move between, and physics said aloud

- The problems of a problem sheet are a list, also when the page sets them as plain paragraphs. Each keeps
  its printed number, and its parts, tables and answers stand inside it, so a listener can go from one problem
  to the next. The last problem ends at the next title or problem, and a part that is only a formula is an
  equation.
- In a document that is not in English, the notes and picture descriptions that are in English are marked
  as English, and those in the document's language are not, so a screen reader reads each in its own voice.
- Listen no longer says “Language changes to English” before its own words, such as “answer blank”, in a
  document in another language, and a wide formula no longer breaks the sentence of a list item in three.
- “**Problem 2** Let …” ends the problem before it, with or without a sign after its number.
- Dots drawn above an atom are said as a “lone pair”, and an open bond at the end of a group is a “single
  bond”. The units above and below a fraction line are both said, also when they are equal.
- Quantum states are read as a physicist would: “bra phi”, “ket psi”, “bra m, cap X ket n”.
- Units written with powers below zero are read as units: km s⁻¹ Mpc⁻¹ is “kilometers per second megaparsec”,
  and M after a number is “molar”.
- Electron shells give their counts (“1 s 2, 2 p 6”), and a charge is said to be one (“N H 4 charge plus”).
- A value with two uncertainties reads “36, within plus 5 and minus 4”, a tilde before a number is
  “approximately”, x̂ and ẋ in a product no longer sound like “x dot product”, and the modal □ is “box”.
- A label of several letters raised on a symbol always says where it ends (“cap F superscript mu nu end
  superscript”).
- Notes beside the text keep their formulas as formulas, where they were typed out as code.
- A table cell that holds text and a formula side by side stays one cell.
- A chemical formula split across two kinds of type, C(CH₃)₃, is mended in the file.

## Pipeline 0.5.43, render 20, speech 10 (2026-12-28): every subject read closer to its page

- Formulas are read aloud closer to what is printed. A limit superior reads “as n approaches infinity”, a limit
  under an arrow alone names the arrow, an integral with a bar over or under it is the upper or the lower
  integral, `|x|²` is “the absolute value of x end absolute value squared”, a matrix ruled into blocks says its
  lines, ⊥ in logic is “bottom” everywhere, and 0.36 with a bar is “0 point 36 bar”. A diagram with arrows set
  in a larger size is converted, not refused.
- A rule of inference is read as “the inference from …, infer …”, not as a fraction, and the number on a
  discharged assumption is no longer a power. A fraction of amounts, such as P(¬A)/P(B), is still a fraction.
- The product of two vectors written with unit vectors is a cross product. Feynman's slash is “slashed p”, no
  longer “crossed out p”, and a number raised beside a dagger is not a power.
- Genotypes say their capitals (“cap B b” for Bb), and letters raised on one letter as both N and n are labels,
  not powers. “min” after a quantity's unit is minutes, not “minimum”, and ½ is “one half”.
- The columns of an aligned equation are read with a pause between them, and a minimum or maximum of values
  set in braces is “of the values, row 1: …”, not a matrix or a system.
- In Listen, the box that closes a proof is “end of proof”. A box to fill in, or to tick beside a statement,
  is still a square.
- Chemistry is read aloud more as a chemist would say it. The lines of a formula are bonds, all of them in
  one formula: R–C≡C–H is “R single bond C triple bond C single bond H”, and –CH₃ opens with a “single bond”,
  not a “minus”. So are R–OH and –OH. A line between two whole molecules or two metals is a “hyphen”.
- An isotope's mass number belongs to its element wherever it is typed: “delta oxygen 18”, “H 2 oxygen 18”,
  “oxygen 15 open parenthesis alpha comma gamma close parenthesis neon 19”. The formula in the file is mended too.
- “9 H” in a list of signals is nine hydrogens, no longer 9 henrys (“L = 5 H” still is 5 henrys), and
  J/mol K ends in “kelvin”.
- The label over a reaction arrow is read before the one under it, and formulas in it are spelled. The double
  bar of a cell is “double vertical bar”.
- E° reads the same with the degree sign as with a raised circle. A charge written outside the braces of a
  formula is read as its charge. One shell after a noble-gas core has an electron count, not a square.
- Gene symbols set apart by spaces are read apart: “v g, b, p r”. Two pauses in a row are one.
- The demo opens at once, also for the first visitors after an update. Its pictures are made with each release
  and not while a visitor waits, and its pages are prepared once for everybody.
- In a table, a footnote's mark after a formula is no longer read as a power of it, a “<” or “>” beside a
  formula is no longer lost, and a formula that cannot be read is shown as it was written, in brackets.
- A table with a second row of column headers, or with a new set of headers further down, names each value
  by the headers above it. A row of data in bold is not taken for headers. A place for an answer in a table says “answer blank”; an empty cell says “blank”.
- Listen counts the empty cells of a row that is mostly empty, says how deep a line of Python stands when that
  changes, and keeps the punctuation of code.
- A page that starts with a tall table keeps all of it: its top rows were taken for the running head. A line
  that is the running head of the document's other pages is no longer reported as lost.
- A word divided at a line end by Word for Mac no longer keeps two hyphens.
- Handwritten, struck-out, bold, italic and highlighted words keep the formula they hold, also in tables.
  “Handwritten” and “deleted” used to stop at the formula or were lost.
- The printed choice an answer key sets in bold is said as marked whatever its words are, not only for T and F
  or yes and no, when the page shows that they are choices. Two words with a slash in a sentence are not.
- On a page read from its picture, a line under words in the file no longer marks them as deleted. Where the
  file has a line through words and the reading marked none, an optional note says to look.
- In bold, “×” before a number is “times” and not “cross”.
- Editing the formula of a table cell keeps the struck and handwritten marks beside it, or says which came off.
- The line after a concentration with an index ([HA]₀ − [H⁺]) is a “minus”, not a bond. A raised circle on a
  letter is “degrees” in a row with an angle. “(2 H)(3 A)” is 2 henrys times 3 amperes.
- Bold words and blanks in the steps of an algorithm are kept.
- Code in a figure or a table cell keeps its lines, and a figure that is only code or text is read as that text.
- A numbered list that starts at another number than 1 keeps its numbers.
- A long document opened to read shows its words first and its pictures as they arrive. On a slow connection
  the words of 100 pages are there after 3 to 4 seconds, not 49. The downloaded file is unchanged.
- The site has a new layout and shorter words. Review asks one question at a time, with its answers in rows
  of equal weight; a document that is ready says to compare it with the PDF first, then to download it.
- Formulas on a page that are unsure of the same letter, such as “Greek omega” or “the letter w”, are one
  question with one answer for all of them. On 795 test pages that leaves 21 questions, not 28. A doubt about
  a digit or a sign, or about only one of several equal letters in a formula, is still asked on its own.
- The final check asks a question only about what the page has. A doubt about how a sentence is best read
  aloud, when the check is not certain, is a note. Correcting the words settles the note.
- A linked picture in a table of a LaTeX file is no longer read as “[Uncaptioned image]”.
- While a long document converts, one step is always shown as in progress: “Putting the pages together” after
  the last page and “Building the HTML file” after the last item. The page looked stuck in both places.
- A long typed PDF is checked about three times faster at upload, so a dense 500-page file is no longer
  refused as unreadable.
- A file whose check takes too long is told so, with what to do, and is no longer called damaged. The same
  holds for a Word or PowerPoint file that takes too long to turn into a PDF.
- Opening a document's page or its record takes about a quarter of the work it did, and the next question in
  review comes up faster. While a large document is being made, other pages no longer wait seconds for it.
- A finished document opens at once the first time. Its page is made before the document is called done,
  which comes a few seconds later than before. A long document of scans then opens in under a second, not
  half a minute, and is ready to read sooner overall. The job page names that step.
- A short document is ready a second or two sooner: no second process is started to make its page.
- What the web process takes from a process that reads an uploaded file is bounded in every case, Word and
  PowerPoint files and requests to the model included. One that a hostile file had taken over could write until
  the web process ran out of memory.
- After an edit, pictures that did not change are no longer encoded again, also after a restart.
- A question about a decorative picture no longer appears and then goes away by itself.
- Checking a Word file at upload takes a fifth of the time, and each PDF starts its check sooner.
- A PDF is checked in one process at upload, not two: a small file in a third of the time, ten course
  files in half. The bytes to store leave that process before it opens a page.
- Uploading a revised version compares its left-out pages and hand-added pictures in one process for each
  file: 22 of them in 2 seconds, not 11.
- The PDFs of one upload are checked two at once while nobody else uploads, each in its own process.
  Ten course files take about half the time again. One place stays free, so the next person's upload does not
  wait for them. The checks of one upload may take three minutes together, not two.
- A few people on slow connections no longer close uploading for everybody: uploads of up to 25 MB have
  room of their own, and one that begins slowly has ten seconds to catch up. An upload whose connection was lost
  is ended after 30 seconds, so the same person can upload again; it took up to five minutes.
- Many large documents opened at the same moment no longer stop every other page: at most 24 requests wait
  to be drawn, and one more is asked to try again.
- Choosing the pages of a long file that is kept already is no longer refused because others are uploading.
- When the database was away for two minutes, a document being converted goes on; it was started again.
- A server that cannot start another thread no longer leaves the process of an upload's check running.
- My documents and the page chooser stay quick while a large file waits for its pages to be chosen: the file
  is read from the database only to show the chooser and to cut out parts. With a 96 MB file waiting, My
  documents takes 15 ms of server time, not 570.
- A long document of photographed pages converts. Its pictures come back in several messages, up to 400 MB
  in all; before, more than 128 MB (about 33 pages) ended the job as if the file had crashed the converter.
  A document over the new limit is told so, and to split it into smaller parts.
- Checking a document whose decisions are still open is quicker: its draft is made once for each change, not
  again for each page turned or each download. The draft leaves the web process's memory five minutes
  after it was last asked for.
- After an answer in review, or a change of a document's title or language, the draft and the file come back
  sooner: only the equations that changed are worked out again, not all of them.
- My documents no longer slows down with documents that have converted only in part: a list of 20 with 5 of
  them takes 25 ms of server time, not 500.
- “Listen as a student” loads each picture when it is chosen, not all of them with the page. On the demo the
  page is 21 kB, not 353, and Play is ready in about a second. In a long document, Next takes
  half the time.
- A page that waits for a document no longer stops looking when its connection dies without a word: it asks
  again after 10 seconds, not after up to a quarter of an hour. If the silence lasts, it says so.
- “Notify me when it finishes” also works while the tab is in the background, where it never came before.
- The storage check at upload adds up a person's documents without reading them: 17 ms for 40 documents, not
  172.
- The web process holds about a quarter less memory in everyday use (`MALLOC_ARENA_MAX=2`).
- A database upgrade writes its log lines as information, not as errors.
- A deleted document leaves more of the web process's memory: also its “Listen as a student” transcript,
  a finished page of it and its pictures. What another process deletes leaves it on a timer: transcripts
  after ten minutes, figures after fifteen, page pictures after an hour.
- A model answer that stops while its connection is kept alive ends at the time limit of one call, about
  5 minutes. Before, it held its document until the document failed, and every document waiting behind it.
- A connection to the model provider that is not made in 10 seconds is tried again, as a refused one is.
- A deleted account's address leaves the web process's memory with it. The database library kept some
  addresses, course names and sign-in ids until a restart, with the statements it had prepared.
- A document with screenshots or other lossless pictures converts with much less work: a page's pictures are no
  longer decoded and packed again each time its text is read. Slides and notes with screenshots gain most.
- In review, the pictures of the next question are drawn while you look at this one. In a document of ten
  pages it opens in about a third of the time.
- In review, a question on another page of the PDF no longer waits for that page's picture to load before it
  shows: the places of the marks come with the page, not in a file of their own after the pictures.
- Two documents convert at once, at most one of them over 20 pages, so a short file no longer waits for a
  long one, and a model service that asks for a slower pace is waited out for up to a minute. No spending
  limit changed: the second starts only when the money both may need is free, and only while 5 GB of memory
  is. `CONVERSIONS_AT_ONCE=1` goes back to one at a time with a restart; the waiting out stays.
- Many people opening drafts, or waiting for a document, at the same moment no longer stop the site. Twenty
  drafts at once made every page wait half a minute and refused some; a request now uses one database
  connection, not two.
- Other pages stay quick while many large documents are opened: a request holds no database connection while
  it draws one. Two long documents and four short ones are drawn at once, so a short one does not wait behind
  long ones. With twenty of up to 100 pages opened together, the slowest check that the site is up took
  under 2 seconds, not 13, and the drafts themselves came sooner.
- Somebody whose access is removed while a document is being drawn for them no longer gets it. A document
  deleted meanwhile answers “not found”, not an error; “Download all” goes on without it, and a joined file
  says that its parts changed.
- Several people opening the demo right after a release wait less, and no longer hold up other pages. Its
  pages are made once for all of them, not once for each, and a finished picture no longer waits for another.
- A typed document converts with about a fifth less computing. The second look at a page uses the picture the
  page was read from, and what is hidden on a page is looked for less often. The wait for a document is
  mostly the model's, so it hardly changes.
- A page with thousands of notes or marks no longer holds up a conversion: one with 4,000 takes 10 seconds of
  work, not 53.
- Turning back to a page while comparing a document with its PDF takes about 15 ms of server time at any length, not
  340 for 100 pages. The whole document is read once for each version, not at every page. The small picture of the student
  page on a document's own page is cut sooner too.
- When Google does not answer as somebody signs in, the page says so and asks to try again in a few minutes,
  as it did for Microsoft, not that something went wrong here.
- In a Word or LaTeX table, a cell that holds only a picture, or a picture beside a formula, says “(picture
  below)” instead of reading as empty. In a very large Word table each picture follows its row, once.
- A course page no longer reads its five latest documents in full at every view: with five of 100 pages it takes
  about 50 ms of server time, not 1,400, and the first view 420. The Symbols page of a long handwritten
  document comes in less than half the time.
- The page chooser no longer reads a large file at every view. Opened again within 10 minutes, one of 300 to 500
  pages takes about 10 ms of server time, not 600 to 950.
- The site stays quick while scanners ask it for thousands of addresses that do not exist. Beside 300 such
  requests a second the landing page took 1.6 seconds; it now takes 7 milliseconds. The page for a wrong address
  is the same.

## Pipeline 0.5.42, render 19 (2026-12-27): the whole site redrawn and reworded, and review asks only what matters

- Every page is redrawn to one design: one type scale, one accent color, few boxes, the same words for
  the same thing everywhere, in light and dark. `DESIGN.md` describes it.
- Every text is rewritten to say what happens and what to do, not how it works inside. Limits are in
  pages, with no dollar amounts. One sentence says who processes a file; the full list of what is sent is on
  the privacy notice, unchanged.
- Review asks only where a mistake would mislead a student and the PDF does not settle it. On 795 real
  pages it now asks 28 questions where it asked 54, and 14 documents of 35 still need a person. Bold or
  not, punctuation, a formula's printed number, unread writing inside a picture and a plain sentence put
  back from the PDF are notes to look at.
- A page read from its picture says so once, not on every line of it, and a note that holds for several
  figures of a page is one line naming them.
- A question about one symbol or word names it ("Does the PDF have “c” or “0” here?") and has a button
  for each reading. A line added from the PDF can be left out in one step. Every card says why it is
  shown, and an optional one says it can be skipped.
- The picture beside a question about words shows the lines around them, and a line says when it shows
  other items too.
- A formula in a sentence is marked where the page prints it, not on its whole paragraph, so the marks
  no longer cover the text, and the picture beside the question shows the formula with a few words
  around it. A table's card lists what was hard to read in it, each as a whole word.
- Text that a slide hides under another box is no longer put on the student page.
- A line of the PDF whose bullet or numbers are stored as other letters is no longer added a second time.
- The font Math1 stores ω as w: it is read as ω.
- The home page shows a whole page of a PDF and the student page made from it, then what to do with it.
- “Demo” opens on pages of the PDF beside what students get; the whole converted page is one link further.
- My documents is one table: each document with its status in plain words, one next step and Delete.
  The upload form is short, and the choices most people leave alone are folded.
- A document's page says its state and the one next step beside a small view of the student page. What
  was found, other file types, storage, sharing and new versions are folded below it.
- “Compare with the PDF” stands beside the download. The small view of the student page loads only how
  the page starts, not the whole file (0.5 MB for the demo document).
- A document about to be deleted says so at the top of its page, with the way to keep it.
- While a document converts, its page shows the steps with their counts.
- The review screen asks one question per decision, with the picture from the PDF whole and before the
  answers. Two readings of an equation stand side by side, and words to judge come first.
- In a large window the answer stays at the foot while the picture and the text are scrolled; on a phone
  or a small laptop it follows what is judged, so it covers nothing. The A key moves to the main answer
  and Enter chooses it, so no key decides by itself.
- On a phone a long equation keeps its letters large enough to tell apart, and its picture and the student
  version scroll sideways together.
- An equation carries the number printed in the PDF ("Equation 2.4"), and one without a number says so.
- A figure's draft description comes straight after its picture, before the alt text. The review list is
  plain rows with one item open at a time.
- With no decision left, the review screen shows the student page beside the PDF page, one page at a
  time. "I have read it against the PDF" records the day, and the student page then says so.
- "Looks right" on an optional note keeps that statement; a change that takes it back says so. In a
  part of a longer file the comparison shows the right page.
- After an answer the screen says what the answer did. Undo gives back the words that were typed, and
  only real differences between the PDF and the student page are counted.
- An equation that could not be read offers its choices in one list, and one whose reading cannot stand
  opens its LaTeX. A picture that fails to load says so where it should be, with what to use instead. Words still marked
  [illegible] are kept with “Keep it marked [illegible]”, not “Looks right”.
- Accepting many, Symbols, Listen, the review record, courses, sharing, the account and choosing the
  pages of a long file are redrawn the same way.
- Crossed-out units and boxed answers are drawn in Chrome and Edge, which had left the lines out, and in
  the Word file.
- A note that only says where a printed box ends (“through the Discussion”) is left out or shortened like
  the other notes about boxes, on the student page and in the demo.
- The statuses are plain: "Converted" where it said "Ready to post", "Needs review" where it said
  "Needs your decisions".
- Accuracy and limits are one table on /limits, and each fact stands there once.
- Who holds what, and for how long, is one list, the same on the security page, the page for
  accessibility offices and the files to download from them.
- A message about how long a document is kept says so in days or hours from now, not as a time in UTC.
  A time estimate that has run out is no longer shown.
- The keyboard shortcuts of the review screen are not shown on a device with only a touch screen.
- The CSRF token on a page is masked anew for each answer: the hosting edge compresses every page, also
  the ones the app left plain because of the token. Forms opened before the
  release still work.
- The second look at each finished page is on in the production profile. Replays of the recorded answers
  run without it.
- Where the PDF's own text is read aloud beside the converted page, a decimal is said as one number
  ("6.4", not "6 period 4") and the full stop of a sentence is not said, as screen readers do. A
  decimal is no longer marked as a difference between the two readings.

## Pipeline 0.5.41, render 18 (2026-12-26): no page or line is lost without saying so, and outages wait

- The public pages lead with the December tests of finished pages, in words: a serious error on 23 of 840
  typed pages over six tests, 1 of 170 in the last, graded by AI models. The November equation test is
  history on /limits, and its charts, the code that read its report and the old heading table are gone.
- Both comparisons with a chatbot stand wherever one does (5 against 3 of 85 single pages, 4 against 4 of
  85 pages in 11 whole files, no clear difference), with the two facts about the whole files.
- No page says or hints that the tool points out its errors: it had asked about 2 of the 23 on typed pages.
- Every page that names a new account's 150 pages a day says first about how many its $1 pays for, counted
  from the settings, also with the second look on.
- Where scanned and handwritten pages are offered, the page says how often handwriting was read right.
- Four wrong sentences of the security and privacy pages are corrected: what a hidden instruction in a PDF
  can do, where the converted files are for a time, what is read in memory, and who makes the backups.
- The backup service deletes old backups also when a new one fails, and always keeps the newest good one.
- "Who can use it" and "what happens to your documents" on the home page open their answers.
- Removed the PostHog analytics integration, which was off and never used, with its settings and texts.
- docs/deploy.md gives one current reason for each spend limit; the outdated ones are gone.
- "Figure 4.32" in the text links to that figure. Before, a PDF's own link could lead to the picture of
  the whole page.
- Transcriber's notes: one on a box stands in its own paragraph and is one short sentence, and there
  is none where the box has a heading. It no longer sits inside the list item or answer before it.
- A compound unit in math ("m/s", "kg·m") is marked as units, so a screen reader says "metres divided
  by seconds" and not the letters.
- A figure's or a table's picture is cut clear of the line of text above or below it.
- In a zoomed or narrow window a figure keeps its printed size and scrolls sideways, as a kept
  equation does. Photos still shrink with the column.
- No stray space between a formula and the comma or bracket after it in a figure's description or its
  caption.
- "Show the original page 137" and the alt texts name the page as its marker does. Before, they gave
  its place in the PDF.
- Word keeps the page numbers: "Page 137" is a short paragraph in the style "Page Marker".
- Lines of a typed page that the page reader left out are put back in place, and the page gets one required decision that names them and shows where they are (`text.lines_missing`). What the reader says it left out is held to the same rule, and so are a table's cells and, outside tables, a line printed more than once.
- Text in a figure's box, in the margins and on a page with hidden text is now compared with the page's own text layer; stretches that were only counted (`layer_flags`, `layer_unrestored`) are gone.
- A table whose numbers are not those of the lines it was read from has a note for the reviewer.
- The dots that lead to a page number no longer cause a note about a changed number.
- A word the page reader marked as unsure is a required decision in every place: it stays in the count
  after it is answered, and a doubted paragraph or list item shows its picture on the review screen.
- An overload, a server error or a failed connection at the model service pauses every request and
  is waited out for about a minute. Before, a 5-second overload left most pages of a document
  unread. While the service is down, or refuses the key or the account for lack of credit, no
  waiting document is started: one small question a minute finds out when it is back. `/healthz/ops`
  answers 503 meanwhile.
- A document the model service or the day's budget stopped part way says "Not finished", names the
  pages the model did not read, and offers "Convert the missing items" before any decision. Before, a
  file with no page read could say "Ready to post". What was already paid for is kept for the next
  try, and a new conversion with more pages unread never replaces the file from before it.
- A finished file nobody has opened says "Converted, not checked yet". It says "Ready to post" once
  somebody who can review it has opened the review, the preview or Listen (`jobs.opened_at`).
- What the page reader told the reviewer is on the job page under "Worth a look", with its pages. A
  test that was not converted as an exam or quiz is said first. Before, the page said that the tool
  had flagged nothing.
- A new account is told about how many pages its daily budget still pays for, before its page limit:
  at upload, on the page chooser and on the Account page. A document or batch that does not fit is
  told so while it waits. Before, the form promised 150 pages when the money covered about 14.
- The review card of scanned or handwritten pages no longer says that the tool does not convert them.
  It says they were not read and has the button that reads them, where the job page has it.
- The job page's card says how many links the file has and how many were left out because they were
  not web addresses. Before, "7 of 11 links kept" named a loss that had not happened.
- After a rollback, a document a newer version converted says "Converted by a newer version": its page
  and its file open, and its review says to wait. Before, both pages answered 500.
- A page the page reader could not build (the model service failed, a spend limit was reached, no usable
  answer) is shown as its picture with the PDF's own text lines and one required decision that says
  why, and "Convert the missing parts" is offered. Before, the old rules' version was served, on half
  of the documents with no decision, so an unread page could pass as finished.
- An answer that came and cannot be used is asked for once more, of Opus 5.6, when the limits allow it.
- A fault in layout no longer costs a page or the document: the page reader still reads it.
- A dense page is read once. The second reading as two halves is gone: the first answers were complete.
- A page's figure close-ups are asked at the same time, and a small logo whose words the reader has
  already written gets none.
- Layout does not search for tables on pages the reader reads, and pictures for the model are encoded
  six times faster with the same pixels.
- A job's time limit leaves room for its longest calls: before, one slow call could end a one-page job.
- CI's replay of the open test files also holds what every page says: a lost heading, a changed
  word or a changed sign fails until the replay record is made again, and the run prints the
  difference. Before, only the number of decisions was compared.
- Removed: `eval order`, `eval ledger`, `make reproduce-rerun` and the headings and tables gates,
  with their records and docs. The replay of the corpus holds what a page says, headings and tables
  included.
- The page reader is on in the code's defaults (`FEATURE_PAGE_READER`, `PAGE_READER_SCANS`,
  `PAGE_READER_TYPED_PAGES`), as it is in production. The CLI and a new installation read pages the way
  the site does; with `MODEL_PROVIDER=openai` it stays off.
- A page that crashes the PDF library no longer takes the whole file with it when the page reader is
  on: it is left out with a note and a decision, as before the page reader.
- `docs/dependencies.md` holds no versions, so a dependency update that changes nothing else passes
  as it is. A new package, a changed license or a missing limit still fails.

## Pipeline 0.5.40, speech 9 (2026-12-26): a second look at each finished page, one level for a numbered series of headings

- New, off until 2026-12-27 UTC (`FEATURE_SECOND_LOOK`): once a file is built, each page read from its
  picture is compared with that picture once more, as a sighted reader gets it and as Listen says it.
  An error it names becomes a required decision that shows what the file says and what the page shows;
  nothing on the page changes. On 71 page versions it found 26 of 35 known serious errors and raised a
  false alarm on 2 of 36 pages with none (docs/page-reader.md, "The second look").
- The privacy page says so under "Coming changes" before it starts, and the job page shows the step.
- Headings of one numbered series ("Problem #1" to "Problem #7", "2.1" to "2.4") have one level in the
  whole file. Before, each page's first problem could be read as the page's title and stand a level
  higher. A number that comes again ("Step 1" of the next experiment) starts a new series, and a
  heading stays under the one it stands under on its page.
- Review: changing a block's words settles a decision about its words, whatever raised it, and "Keep
  as image" is offered for such a block with its picture. A decision made before a document is
  converted again is not carried over an error found since; an edit is made again and the block
  still asks. A paragraph left out, or an equation given back to the text, comes back and asks.
- Review: a change saved on an item that still waits for its decision (a table with a problem left, a
  description saved for later) is kept when the document is converted again. Before, it was lost.
- A model's answer that could not be read is asked again when a job is tried again; before, the
  unreadable answer was kept.
- Speech 9: a procedure's name in capitals ("UNION", "PUSH", "POP") is said as a word, also where its
  letters are element symbols. The same holds
  for a name set upright before a bracket: `GET(x)`.
- The Listen transcript is made in the pipeline (`pipeline/listening.py`), so a step there can read it.
  An item in a list or a definition links to its own place in the page, not to the whole list.
- The evidence page, the offices page, the comparison guide and the information sheet state the
  December tests of finished pages (docs/eval-whole-pages.md): no clear difference from a current
  chatbot in serious errors.
- Corrected: the site said a person reviews every equation and table converted from a scanned page.
  Since the page reader took over scans the tool asks only about what it is unsure of, so the pages
  now say to compare each such page with the original.

## Pipeline 0.5.39, render 17, speech 8 (2026-12-26): every typed page can be read by the page reader, estimated values and marked answers are said

- Render 17: every value a figure's description holds reaches the student. A data table read off the
  picture is written with the caption "Data read from Figure 3; the values are approximate", and a fact
  with such a value ends in "(estimated)" unless its own words say so. Before, both waited for a
  reviewer to choose "Add the data table", so a file nobody reviewed said "the values are in the
  table" and had no table. This holds for documents converted before this release too, reviewed ones
  included, when their page is made again; "Remove the data table" on the figure's card takes it out.
- One cell nobody could read no longer drops a whole table of estimated values: the cell says
  `[unclear]`.
- A figure whose values are several tables (its panels) keeps all of them, each under its own caption.
  Before, only the last one was kept.
- The page reader's list items keep the numbers printed beside them ("3.1") in a list with bullets too;
  a passage in another language says which one; a footnote and its mark are linked both ways, as on
  pages the layout reads; the lists and paragraphs of a figure's long description keep their order.
- The reader's prompt (version 2) asks for footnotes, languages and where a figure's values come from,
  for short descriptions of photographs that only illustrate, and for a note only where a student would
  miss something without it. No close-up is taken of such a photograph.
- Text nobody can see on a page (no ink, under 2 points, under a picture or a fill, or in the colour
  of what is behind it) is no longer sent with the page's picture, and almost white text is washed out
  of the picture itself, where a model could still read it. Black text on a white panel is never taken
  for hidden, whatever box its font states.
- A new account can use at most $1 of a day's model budget, so one account cannot use up what all new
  accounts share.
- Review: "Add the data table" and "Add the estimated values" are gone. The card shows the table as
  students get it, and "Remove the data table" stays. Stored results and records still open.
- Speech 8: a value with its uncertainty (`36^{+5}_{-4}`) is said "36, plus 5, minus 4". It was "36
  sub minus 4 end sub to the power plus 5".
- Speech 8: a unit with a Greek letter typed outside its text group (`5\ \mu\text{m}`,
  `10\,\text{k}\Omega`, `4\ \Omega`) is said as the unit, "5 micrometers", and is one token on the
  page, so a screen reader names it too.
- Speech 8: a numbered charge says "charge" ("S O 4 charge 2 minus", "A l charge 3 plus"), and a formula
  typed in one group (`\mathrm{SO_4}^{2-}`) no longer reads its charge as a power.
- Speech 8: a circled dot as a subscript (`M_\odot`) is "sub sun". The page tells a screen reader the
  same for it and for an uncertainty (`intent`, written only from our own reading).
- Speech 8: a raised T is "transpose" where the expression shows a matrix or a vector (a bold letter,
  a bracketed array, a product written that way) and "superscript cap T" where T counts something
  (`\gamma^T V(s_T)`); a probability in braces says "given", what a sequence runs over follows it
  ("from i equals 1 to n") and is no script of its bracket, a system of equations says where it starts
  and ends, bars round a set are said as bars, and a superscript that is a sign, a word or a bracketed
  letter is "superscript", not a power. "→ ∞" is "approaches infinity", three typed dots are "dot dot
  dot", and `30{,}000` is one number. Bold numbers are bold on the page and said "bold 0.66".
- Speech 8 says a meaning only where the expression proves it, and else the sign as it is printed:
  "slash", "perp", "parallel", "turnstile", "vertical bar", "superscript" for a script that may be a
  label or an index.
- Nearly every LaTeX command the converter has a printed sign for is accepted (integral averages, sized
  bars, crossed out letters), in the pages read and in a reviewer's own LaTeX. Before, a list of its
  own refused many of them and the formula was kept as a picture.
- A list item that runs over a page break is one item on the pages the page reader reads, unless
  the next page prints a marker for the rest.
- A note beside a glossary entry stands inside its term or definition. A table whose page prints no
  header is a note, not a required decision. A list that goes on from the page before keeps its
  numbers.
- Speech 8: a line between atoms is a "single bond" beside R, a charge or a mass number too.
- Listen keeps the space before a decimal with no zero ("equal to .95"), says "blank" for an empty
  table cell, counts the rows it reads, and speaks the formulas in program code.
- A list item, and a definition, holds its own blocks: a paragraph, display equation, table or figure
  under "2." stands inside item 2, on the page and in every download, and the list goes on after it.
- The title of a file with no usable title of its own is its first top heading, which is then the
  page's one top heading and not said twice. A heading that is one of several at its level, or the
  first of a numbered series ("II. Methods" before "III. Results"), names a section, so then the file
  name is the title. No heading level is skipped
  under a title that is added.
- A picture with no number of its own is "picture 2 of 5", not "figure 2 of 5", which sounds like a
  printed number.
- The page reader: words that run over the cut of a page read in two halves are one paragraph again; a
  footnote's number is no longer taken for the number of an equation in it; writing it could not read
  inside a picture it describes is an optional notice on that picture, not a second picture "not
  converted"; a formula and bold in program code are kept; a decoration nothing proves is said in the
  reader's own few words.
- Tables read by the page reader keep the letters of a unit in a heading ("Velocity (c)").
- The document's language is judged without the passages the page reader marked as another language.
- A link or a drawn line counts for a passage only when it covers more than half of the letters it
  touches, so an icon's link over one letter marks nothing.
- A long description keeps the lists inside its lists: a tree of the page is a nested list, as the
  reader wrote it. Before, every branch stood on one level.
- Titles and the contents list show a formula as its characters, else as it is spoken; "[equation]"
  stands only for one that was not converted. A file's own title that names no document ("My title") is
  not used.
- Letter styles in formulas (bold, script, double-struck) are written as the Unicode letters browsers
  draw; a page that asked for them with `mathvariant` showed plain letters.
- Listen says a merged table cell under every column, and in every row, it covers. It announces a
  footnote, reads program code one line at a time, and keeps a blank apart from the word before it.
- Speech 8: a unit typed as text with powers ("J mol^-1 K^-1") is "joules per mole kelvin", "1 ∼ 10" is
  "1 to 10", the square that ends a proof is "end of proof", and a matrix with dots says no size.
- Speech 8 says a sign as it is printed unless the formula itself proves what it means. `[X]` is
  "open bracket cap X close bracket", not "the concentration of"; an arrow is "reacts to form" only
  between two species; bars round a capital are bars, and one formula says all its bars one way; a
  cross in a product with a vector is "cross"; "tilde sign", "equals with a dot above" and "circled
  plus" replace guesses.
- Speech 8: a fraction says "end fraction" whenever something follows it, and one with a product below
  the line says where it starts too ("the fraction a over b c end fraction"), and so does one with words
  before or after it. `{}^1/_2` is a fraction.
- Speech 8: a label over or under a sign says where it ends; an element symbol made of two others is
  said by its name ("cobalt", not "C o"); a lone capital in a unit's place is not a unit.
- Speech 8: more units are said as words (angstroms, millimeters of mercury, atomic mass units, "joules
  per photon"), and a ruled grid of unit conversions is a fraction of products.
- Lists that stand beside each other stay separate lists; choices with no printed letters get none; two
  equations on two lines of a table cell stay on two lines, in Word too.
- A table the page reader read keeps every row heading it marked, so it asks no question about them.
- Text read from the picture takes no bold or italics from the PDF's hidden text layer.
- LaTeX: the whole standard AMS symbol set converts (`\geqq` and the rest), and so do sized braces
  before a letter (`\big\{a`).
- A page whose reading of a formula was empty no longer stops the conversion.
- A table the page reader read, on a page that prints no headers for it, is no longer a required
  question; its card still offers the first row or column as headers.
- Database: the table of the emailed sign-in links (`login_links`, unused since 0.5.38) is dropped.
  Going back past 0.5.38 needs `alembic downgrade a4d8e2f6b915` first.
- A page in columns that is too full to read at once is read in two halves and put together column by
  column; a word cut in two at the cut is one word again. "pre-" before "and post-test" keeps its hyphen.
- The running foot (who teaches it, where, a form's "Name ____") is read once at the start of the
  document, as the running head is, without the page's number. Words printed inside a blank are kept, and a raised reference number
  whose note is on another page is still raised.
- A line through the middle of some words that runs on past them (a divider, a chart's frame) no longer
  marks them as deleted.
- Speech 8: two thick spaces side by side are a pause, a script with a comma is "superscript", and bars
  round a named quantity (`|\text{Perm}(n)|`) are "vertical bar".
- The public demo is converted again with every page read by the page reader: 13 pages for $0.60.
- An answer key that marks "T" or "F" (or one of "Yes / No", "A B C D") only by bold says which one:
  "marked: T end marked F", where the choices stand on one line. Screen readers and braille
  displays do not say bold.
- Listen says a table row's labels where they stand, so a form's "Name ____ Phone ____" keeps each
  blank beside its label.
- Speech 8: "00, 01, 11, 000" and "100, 010, 001" are lists of strings and no thousands; a dash drawn on either side of a
  matrix's row is "dash"; a dot after a fraction that is a vector is "dot"; `\lrcorner` between two
  terms is "interior product"; a transpose set after a subscript is one.

## Pipeline 0.5.38, render 16, speech 7 (2026-12-24): the page reader can take every typed page, and the emailed sign-in link and the separate showcase are gone

- The emailed one-time sign-in link is deleted. It was always off and no email provider was ever
  wired in. Its three settings, its pages (`/login/email`), its limits and its tests go with it.
  Google, Microsoft and the development sign-in are unchanged, and nobody is signed out.
- Database: the table of the class links (`job_links`, unused since 0.5.36) is dropped. The emailed
  link's table (`login_links`) stays until the next release, because 0.5.37 deletes from it when an
  account is deleted; `alembic check` leaves it out (`web.database.TABLES_WITHOUT_A_MODEL`).
- `CRON_TOKEN` is out of `.railway/railway.ts`: 0.5.37 starts without it, 0.5.35 does not.
- Web: `/demo/compare` shows pages of the stored demo beside their PDF, the questions a person would be
  asked about them, and equations read aloud from the PDF and from the page. It replaces the separate
  static site: `site/`, `make site`, its build step in the image and its tests are gone, and every
  `/showcase/` address answers 301 to the page that took its place.
- `/limits` says how a registered test's documents and answer keys are fixed, and links stemcheck.
- `demo rerender` no longer takes `--no-note`, which only the removed examples used.
- The page reader can take every typed page (`PAGE_READER_TYPED_PAGES`, off). It replaces
  `PAGE_READER_NO_MATH_PAGES`, which took only pages with a table, a figure or a gap in their text
  layer. With it on, a page of plain text is routed with the reason `typed_text`; a page with nothing
  on it is never sent; and a scan or handwriting still waits for the person's own choice.
- With it on, a typed page the reader could not read, or that a spend cap stopped it before, keeps the
  text layout read from the file, and the job page and the Record say so for that page.
- A paragraph that runs over a page break is one paragraph on the pages the page reader reads too
  (scans and maths pages included), when both pages say it goes on. Before, it was cut in two there,
  and layout's own joins beside such a page were lost.
- A formula in the later part of a paragraph that runs over a page break is read with the line it
  stands in, not with the x-range of the paragraph's first part on the page before.
- The page reader's words are held against the PDF's own text on pages with a frame, a shaded box or
  a background too. The check took any large drawing for a figure and skipped the text on it, so it
  did not run at all on a PDF printed from a browser, and its reviewer was told that nothing in the
  PDF could confirm the text. It now skips only the figures layout made.
- Review: leaving out a page takes exactly that page's words. A paragraph that runs over its edge is
  cut there and is whole again when the page is put back. Before, such a paragraph went or stayed as
  a whole with the page it starts on, so words of the next page were lost or words of the page left
  out stayed. A joined paragraph now says where each page's words begin (`Element.later_parts`).
- The privacy page can state that change before it starts: a picture of every page of a PDF, with the
  page's own text, is sent to the model that reads it. Once it is on, the rows it covers are not listed
  beside it, and the dated list keeps the day each kind of material was first named.
- Review: handwriting kept as an image on a typed page is said not to have been converted, no longer
  that the tool cannot convert it.
- Review: an equation the page reader made is no longer said to read as "nothing" in the PDF. The
  equation keeps what the PDF stores for it, taken from the lines the reader cites, without its
  printed number; where the lines hold other words too, nothing is said about the PDF's text.
- Student file (render 16): the lines of a derivation line up at their equals signs in Chrome, and
  the rows of a cases bracket start at the same place. Chrome ignores MathML's own column alignment
  and centred every line. Its fractions are drawn at full size, not as small ones. Stored files are
  written again when they are next opened.
- Review: text read from a page can be kept as a picture only when a picture of it was stored, which
  is when it needed a decision. Before, choosing that for any other paragraph removed its words from
  the student file and put nothing in their place. A file made that way has its words again, and the
  review screen and the Record say that they are still text.
- An equation the page reader made and a person refused says "not converted" and warns when the PDF
  holds it as a flat row of characters (a fraction read "cd", two rows run together). Two equations
  taken from one line no longer claim each other's text.
- Words changed in a paragraph that runs over a page break are carried to a new conversion when one
  of its pages was left out.
- Canvas page: a space in maths keeps its width ("125 m/s" was "125m/s", and two equations on one
  line ran together). Canvas removes the attribute MathML has for it.

## Pipeline 0.5.37, render 15, speech 7 (2026-12-22): Opus 5.6 and Sonnet 5.6 read every page, and rules made for single files are gone

- Figures: one prompt instead of six (10,648 words to 1,155), with a short part added for an exam. It
  sets no length for a long description and no size for a table.
- Figures: a table is asked for in one field; its values are held against the figure's own text by
  one comparison, and values the model calls printed that the text lacks, or has less often than
  the table, ask a person.
- Figures: a person is asked for a named reason (a part the model marked unsure, lost writing, a
  failed check, no usable description), no longer because the model's confidence is under 0.85.
- An exam's figure is sent the labels the PDF prints in it, as any other figure is.
- The Anthropic SDK is 2.25 (was 1.15). It sends API version 2026-10-21 and the key as a bearer
  token; what each request asks is byte for byte what it was.
- Opus 5.6 and Sonnet 5.6 answer every question; no 5.5 model and no Haiku is asked, and the
  settings refuse a 5.5 model in any role. The recorded answers the tests replay were asked again on
  5.6. An answer the provider stopped because it never matched its schema is asked once more.
- A request a model refuses is asked once of the other 5.6 model (a page or a figure close-up the
  page reader's model refuses goes to Opus 5.6) and recorded under the model that answered; the
  provider's own switch to an older model is off.
- `ANTHROPIC_STEP_MODELS` gives one step (equation, figure, table, page order, page reader) a model
  and an effort of its own. It replaces `PAGE_READER_MODEL`. A model that is neither the main nor
  the cheap one is asked at the main effort, not the cheap one.
- LaTeX: a description list, a theorem's or proof's title, an author's lines and `\date` keep their
  formulas (a fraction was read "a+1b"), links and nested lists, tables and displays; an entry with
  no term is no longer lost, a theorem's title stands before a formula or list that opens it, and
  a list item's formulas and paragraphs keep the order of the source. Word: a definition keeps its
  formulas, links and pictures.
- LaTeX and Word: a formula in a heading, a note or a figure's caption is written as maths, as in a
  sentence, not shown as LaTeX code, and one that could not be read is one required decision; a
  formula in a table's caption is written as maths and said in words. LaTeX: a table too large to
  keep as a table is a list with a required notice, at the limits a Word file has (a 310-row table
  became 310 items with nothing said).
- Word: hidden, struck and fixed-pitch words are found through the styles a style is based on
  (hidden words styled that way were shown to students), a run that switches its style's hiding or
  strike off is read, and a font is fixed-pitch when the file's own font table says so.
- A conversion stopped by a file with far too many drawing instructions or links says that this
  file cannot be converted as it is, not that the cause is unknown with a "Try again": each stop
  code states its kind once, beside its sentence (`outcome.FAILURES`).
- A finished document that a person should look at before posting says "Converted: 2 things to
  look at" and names them all: only the first was said, and none beside a part shown as a picture
  or not converted. A Word or LaTeX file is no longer held back because nothing compared it with
  its printed pages, which is true of every one: that line is under "How this file was read".
- A paragraph whose words were changed and that was then split into parts gets both edits again on
  a new conversion, or both are listed as not made again: the changed words were lost with nothing
  said. Of two paragraphs that say the same, a split is made again on the one in its place.
- Why a decision was asked lists only what asked: a note beside it (a long description) is no longer
  counted as a reason, in the figures, the usage events and the review order.
- "2 lower-risk decisions are left" is said in two short sentences, and only once a higher-risk
  decision was made: it stood over documents that never had one, and pushed the page's picture
  down so far that a low mark was under the edge of a 1280 x 720 window.
- A table's caption is counted once when the finished page is held against the result, so a table
  whose caption is on the page is no longer asked about as text missing from it.
- A heading has one note, that only weak signs say it is a heading; the six others and the
  confidence number, which decided nothing, are gone.
- Several places of a page with the same doubt and the same proposed answer are one decision. Its
  card shows every place, one accept takes them together, and each can still be opened and
  answered alone. A proposal with more to check than the card shows (another reading, a long
  description, a data table) keeps a card of its own.
- On handwriting stored as pen strokes, the letter-case and raised-mark checks are gone (they found
  about half or fewer of the errors put in); writing the reading left out is still looked for. On a
  page the page reader read from its picture, the note about ink outside its blocks is gone: it found
  none of 3 real losses and was wrong 28 times.
- A page of drawings under a hidden text layer is one of two things: pen strokes are handwriting,
  anything else is drawings. It is no longer refused as handwriting because its marks are simple
  curves.
- Columns are found in any script that parts words with spaces (Greek, Cyrillic, Hebrew, Arabic),
  and on pages of four or more: such pages were read line by line across the gutters. A line drawn
  across the columns ends them: what stands above it is read before what stands below it.
- A line at the head or foot of a page is left out only when other pages of the file show it: a
  number that counts up with the pages, or the same words at the same place. A last answer such
  as "150" or "mild" was dropped as a page number without a notice. An instruction set like the
  text that stands on every page ("Show all work.") is read once. Where nothing shows that a number
  is the page's, it is read out as a paragraph of its own before or after the text: on a one-page
  file, on pages chosen from a longer document (12, 15, 19, 40), and where a line that changes from
  page to page stands between the number and the page's edge.
- On a slide, a line or a wide picture above the title is left out only when it repeats from slide
  to slide; it was dropped from every slide without a notice.
- A font that stores a sign under the wrong name (a journal's printed "=" stored as "¼") no longer
  makes every formula set in it a question. The document's own readings say which characters a font
  names wrongly: those where the readings have a sign between the same neighbours. They say
  nothing for or against a reading, in the equation checks and in the page reader's comparison
  alike, and the file gets one note (`signs_misnamed`). A wrong digit or letter in such a formula
  still asks, and so does a character every reading drops and a sign read as another sign.
- A wrong digit, sign or unit in an ordinary sentence of a typed page is noted for the reviewer, at
  its place, with the reading and the PDF's own text; before, it passed without a word. It is a
  note, not a question, and only where the words on both sides agree.
- LaTeX that only changes how a formula looks (`\textcolor`, `\scriptstyle`, `\phantom`, `\smash`)
  no longer fails the whole formula, and `\cancelto`, `\prescript`, `\ket`, `\bra`, `\dddot`, `\SI`
  and `\qty` with a plain unit, `\genfrac` for a fraction or a binomial, `smallmatrix`, `rcases` and
  an underlined space (a line to fill in) are converted and spoken. `\sideset`, `\SI` with unit
  macros and `\genfrac` with other brackets are still refused.
- The decoder that named the characters of a formula drawn as outlines is gone, with its table of
  7,758 glyph shapes: it worked for one publisher's fonts and named nothing in 187 unseen files.
  Such a formula is read from its picture, as every other drawn formula already was.
- Whether something is chemistry is decided once, where the page's MathML is written, and the spoken
  reading follows that answer; the speech had a second set of rules. `\mathrm{CO}_{2}`,
  `{}^{4}_{2}\mathrm{He}` and `2\mathrm{NO}` are now chemistry in the page as they are in `\ce`, and a
  formula with one symbol (`\ce{S8}`) is said "S 8". A graph `\mathrm{K}_5`, a force
  `\mathrm{F_2}`, a Reynolds number `\mathrm{Re}_2`, `\mathrm{P_2V_2}` beside `\mathrm{P_1V_1}` and
  `5\mathrm{N}` are not marked as chemistry. Speech version 7: a stored reading is made again when it
  is shown.
- A bold digit (`\mathbf{0}`, the zero vector; `{\bf 1}`, the vector of ones) keeps its bold in the
  page and in the reading, "bold 0", as a bold letter does.
- A rebuilt table is asked about only when a word stands in another row, column or merged cell than
  in the PDF: an empty row or column, or a merge of empty cells, that one of the two readings has
  and the other lacks asks nothing (`table_step._facing`), unless the lines of that row or column
  are drawn on the page, where a student writes in it. The equations in a table's cells, the
  table card and "Read this cell again" find a cell's place in the PDF the same way.
- A matching question the model calls no table is written as text without a question: the numbers its
  items open with ("3. ____") are labels, not values that would lose their column.
- Tables a tagged PDF states are read with their merged cells (`ColSpan`, `RowSpan`). A table with one merged cell was refused before, and its grid guessed from the page.
- The table finder has 12 fewer constants and 210 fewer lines. Gone: splitting one box into two
  tables, the numbered question cut off a box, and the frames joined when the detector is stopped.
  One test with two limits says a box is a picture where there were three tests, and one rule says
  what a "Table N" line proves. What one drawn cell holds, a shade with no
  text on it or a formula drawn as outlines, no longer makes a schedule, a form or a book's table
  of values a picture. Two unruled tables in one box now stay one table unless a "Table N" line
  stands between them.
- The rows above the first rule drawn across a table are its header, also when they hold numbers
  ("Region | 2019 | 2020"): a value in the first row kept it from being marked.
- A table with no caption is called "Untitled table 1 of 2" to a screen reader, not "Table 2 of 4",
  which stood beside another table's printed "Table 3".
- A picture only the model calls decoration no longer asks a person: its own description is written
  when the model gave one, else the file's alternative text or its kind ("Photo, probably
  decoration"), with an optional note. A chart, a diagram or a captioned figure called decorative
  still asks.
- Alternative text has one limit, 300 characters. The note at 150 is gone.
- A drawn rule in one column of a page is told from the blank of a line in the other by the page's
  region tree, on any layout the tree reads; a second search for a gutter is gone.
- In a PDF, a formula keeps the bold vector at its edge: **k** in "2 i − 3 k" was cut off as the
  unit of the number, and **A** in "A = 2 i" was left in the sentence as the article "A".
- A printed page with an icon beside its figures is no longer kept as a picture with a decision
  because a figure on it has curves that look like pen strokes: the icon is a figure of its own,
  and only pen marks outside every figure keep the page.
- Layout: eleven rules for single files are gone. A formula drawn as outlines in a shaded panel
  (a textbook's worked example) is read in its sentence whether the panel has a rule under its
  heading, an underlined link or neither, and so is one with a word beside it on the open page; a
  panel with any other drawing in it is one picture. A list of ions or of reactions on one line is
  one formula.
- Layout: a full stop, comma, colon, semicolon, question mark or hyphen drawn after such a
  formula is in the sentence again, and so is a bracket the sentence opens after one. A panel with a
  brace as tall as the cases it holds is text, not one picture. A display drawn on the line over or
  under a sentence no longer joins the sentence's own formula and scrambles its words.
- Inline maths: the article of "X = a real number" is the sentence's again, not part of "X = a".
- Layout: an equation number belongs to the nearest line of math in its column that has none, one
  rule in place of five. A digit between tall brackets ("B(1/2, ...)" read "(1 )") is no longer
  taken for the number of its formula and left out of it.
- PDF: a plain line such as "3 Forces" in body type is a heading only when the model that reads the
  page's order says so. The rule that guessed it from a list of 54 verbs changed none of 321 PDFs.

## Pipeline 0.5.36, render 14, speech 6 (2026-12-22): confined parsers, a finished file survives a new conversion that is cut short, and what nothing used is deleted

- A decision carried onto a corrected file never copies or affirms words the new file changed (a
  unit's case, an equation's new id, a new caption): a decision about the words is asked again,
  and only what does not depend on them (a level, a table's edited cells) is carried.
- `n != 6` in a file an author wrote is read as a factorial, as TeX sets it; in a reading or a
  typed correction a spaced `!=` stays "not equal", unless the expression has another factorial.
- A file is made and handed out from one version of the document: a change made while the file is
  being built (a title, a contact line, a decision) can no longer be missing from it, or let a
  document with a decision open out as a ready file, in any download, view, Listen page or zip.
- Google sign-in for a person with linked addresses whose Google account was recorded before its
  address was kept: another Google account on any of their addresses is refused until the
  recorded one signs in again or an admin removes a linked address.
- A finished document that is converted again, or has its scanned pages read, keeps its file and
  decisions when the new conversion fails, is canceled, or is cut short by a spending limit or the
  model service and leaves more unconverted than the file already there; the page says the new
  one did not finish and offers it again.
- `readablestem ops forget-google ADDRESS`: the way back in for a person whose recorded Google
  account is not the one they sign in with.
- When a conversion finishes while the keyboard is on "Cancel" or "Delete", focus moves to the
  status instead of the top of the page.
- The queue alarm and the waiting time on a document's page count from when the document was last
  queued (`jobs.queued_at`), not from its earlier run or its upload.
- Review: the symbol choices on an equation card are headed "Symbols the tool was unsure of": they
  are the page reader's own doubts (`Element.alternatives`), and no second reader is left to differ.
- Word export: a link to a list whose first item opens with a paragraph or a page marker lands in the
  item's words; before, its bookmark was an empty paragraph that took the item's number.
- The title notice points at the title box instead of quoting the title ("The title students hear is
  now the one in the title box."): the title comes from the document, and a notice lives in the
  session cookie.
- The course notices name neither the symbol nor the course: "Symbol added.", "Symbol removed.",
  "Added 2 symbols to the course.", "Remembered for this document's course." A notice lives in the
  session cookie, which is signed but not encrypted, so it carries no user content (`deps.flash`).
- An equation reading with nothing printable (`{}`, `\text{}`, an empty matrix) fails as `empty` for every caller, and a model's reading that is a sentence alone (a refusal written as `\text{...}`, plain prose; not `\text{NaCl}` or `\text{force = mass}`) fails in the equation step and the page reader; before, both were accepted with no speech.
- An equation with no speech (`speech_empty`, `speech_failed`) asks a person; it was an optional note. The page reader's equations follow the same row.
- A main-model reading of an equation no check can hold (no text layer, no agreeing page reading) asks when its stated confidence is under `abstain_confidence`, as a figure's does (`triage.unchecked_under_line`).
- `clean_latex` drops `\tag{…}`, `\tag*{…}`, `\label{…}`, `\nonumber`, `\notag` and a Markdown code fence around the reading; each failed the whole equation before.
- The converter takes `\blacksquare`, `\Box`, `\complement`, `\dag`, `\ddag`, `\S`, `\hslash`, `\mho`, `\smile`, `\frown`, `\mathds` (as `\mathbb`), an escaped `\&` and the plain TeX font switches `\bf`, `\rm`, `\it`, `\sf`, `\tt`, `\cal`, which end with their group, cell or row (one that cannot be written as a font command, `\bf \frac{a}{b}`, still fails); each failed the whole equation before.
- A table whose caption is kept on both the element and its grid is held to one caption, the one the page draws. The check for lost words counted it twice, so a long caption on a small table asked a person about words that were there.
- Speech says a sign by where it stands: `\exists!` "there exists a unique", `x != y` "not equal to" (`n! = 6` stays a factorial), `\triangleq` "is defined as", `\bot` alone "bottom", `x^\star` "x star", `\arg\max` "the arg max over", `\triangle` "triangle", `!p` "not p", `f(\cdot)` "dot", `A^\complement` "A complement", `\S` "section", a double-struck digit "double-struck 1" (readings from MathCAT's rules and common US speech).
- The spoken-equal scorer reads `\text{if $$x$$ ...}` as `\text{if $x$ ...}`.
- A table whose grid cannot be read counts its page as a search not made (`tables_not_searched`), once a page; it was dropped with only a log line.
- A replay counts as stopped only for a table-search fact with the reason `time_limit`, and a measure run refuses to start where the table detector cannot be loaded (`measure.NoTableDetector`).
- A proof run records a job whose page render or input count failed as crashed and runs the next job; before, the error ended the run. A batch's cancel is asked again after a dropped connection.
- LaTeX holding a control character other than a newline (a backslash a JSON string ate: `\frac` read as a form feed and `rac`) is refused (`control_character`) and goes to review; before, `clean_latex` stripped a leading one and the rest converted, said as "r a c". A table cell holding one is maths that fails (`invalid_latex`), not words. LaTeX from a `.tex` or Word source or typed in the review screen has no JSON in between: its tabs and CR line ends are read as white space first (`validate.tex_white_space`), and the converter itself (gold, eval and proof scoring) is unchanged.
- On the image-page pass a figure's or table's caption formula that does not validate asks (`inline_math_invalid`), as one in a paragraph does; it stayed in the caption as bracketed LaTeX with no ask.
- The review record says what an edit changed: each edited LaTeX, alt text, description, heading or
  text row carries its before and after.
- The review record names the file's version (`183ec7-3`, as on the job page) in place of a bare
  reference.
- The owner's review record CSV gives the owner's address where the page says "you"; a reader's CSV
  still has no "by" column and no address.
- The record, the generator tag and `readablestem --version` name the pipeline version;
  "ReadableSTEM 0.1.0", a package version never bumped, is gone (`__version__` deleted).
- Accept is no longer offered on an item a person already edited.
- Downloads are named from the uploaded file (`Lab-3_kinematics-183ec7.html`), the title only when
  the name has no letter or digit: HTML, Word, EPUB, Canvas (and its Files folder), Cartridge, the
  record and the zip entries.
- Every zip (batch, course, all documents, account export) holds each document's review record as
  `records/<name>.csv`, and `contents.txt` maps each file to its upload.
- Invited and office accounts may upload 60 files in 10 minutes; open sign-up keeps 15. The refusal
  says the rule and when it clears, and the upload form's file-type details state it once.
- The same file twice in one upload (or one zip) is converted once and its pages counted once; the
  upload page warns when two chosen files have the same name.
- The exam hint names the file whose name suggested it.
- A LaTeX edit with a `\left` or `\right` not followed by a bracket, bar or dot (`\right =` lost the
  "=") is refused in words, as other failed checks are.
- Deleting a document says which one went in the line that confirms it: its upload time and pages,
  as My documents shows them (not its name: the notice lives in the session cookie).
- Downloads named from the uploaded file carry that name in `Content-Disposition`, the one header
  the privacy canary now allows it in.
- The printed level tags of a teacher edition ("[BL]", "[OL]", "[AL]", "[All]") stay in the
  paragraph they start, as `[Visual]` already did. Layout took them off on purpose, but a
  disability-office director and a blind student comparing the public demo with its PDF both
  read the missing tags as dropped text and began to doubt the rest of the file. A document that
  prints such tags now reads them. The `teacher_tag` glyph reason is gone: no stored record
  checks a reason against the list, so older records that carry it still load.
- The bold labels inside a worked-example box ("Solution", "Discussion", "Procedure") are bold
  text again, not headings. Since the region tree went on, each drawn box is a column of its own,
  and the rule that compared a label with its column's text edge found no edge or an inset of
  zero, so it marked none. It now reads the tree: a label inside a drawn box counts. On the
  headings eval 12 of these labels leave the predicted headings (113 to 101); the 96 matched
  headings are the same.
- The eval guard asks for the replay record (`burden-corpus.json`) when the page reader's
  prompts, modules or model change: the `latest-*` reports are made at the code defaults, where
  the reader is off, so a re-made document report passed a reader change it never sent. A
  prompt, a text held in Python or a model setting that no table of `scripts/eval_guard.py`
  maps is now refused with the table to add it to, instead of passing on the document report;
  the ones that were on that default are mapped to the reports that send them.
- The showcase's links to the app work again: `site/build.py` had `APP_URL` with a trailing
  slash, so every footer link was `https://readablestem.com//demo` and the like (404).
  `tests/test_site_build.py` now fails on a doubled slash after the host. The showcase's headline
  numbers come from `web/proof_facts.py`, as the app's home page does, instead of a second parser
  of PROOF.md, so the two sites show one set (fresh5, 0.5.9). The method page names PROOF.md as
  the first registered result; its PROOF.md limits list goes with the parser.
- A tagged PDF whose role or resource names are not UTF-8 (a Latin-1 accented style name such
  as `/Titre#E9`) keeps its page's stated figures, headings and tables. MuPDF's name calls
  raised on such a name and the page's tags were lost with only a log line; a role is now
  mapped through the RoleMap by the name itself, and is no standard type unless it maps to one.
- A page of thousands of separate small shapes (a scatter plot drawn dot by dot) is laid out
  in seconds, not minutes, with the same result: the touching shapes behind a drawn box are
  grouped through a grid of the page rather than by comparing every pair, and the formula
  check of a box builds its lists once rather than once per shape (40,000 dots: 303 s before).
- The table detector's trial reading in a child process stops on a page that takes more than
  6 s and goes on from the next page. A page of 1,200 plot markers early in a file took the
  whole time of the file before, and the ruled tables on the later pages lost their search; now
  only the slow page is listed as not searched, with the notice it had.
- The trailing-slash and www redirects move only a plain path (letters, digits, `_ . / -`), the
  rule the sign-in return already used. `/%5Cevil.example/` and `/%09/evil.example/` were
  answered with a 301 that browsers followed to another site, and a CR or LF in the path made the
  server log an error; they now answer 404. A repeated form answer goes back to the Referer only
  when it is such a plain path (`forms._back`).
- Once an address has signed in with a Google account, a Google sign-in for it with another
  account (another `sub`: a deleted and re-created account) is refused with a short page and
  `login_refused reason=subject_mismatch`; the first sign-in links as before, each linked
  address keeps its own account, and unlinking forgets it. Migration d2b6e8a41c57 adds the
  address to `auth_identities`.
- Every child that parses uploaded bytes (PDF probe, outline, parts, page moves, page images,
  the conversion child, the Word check, LibreOffice) starts confined (`sandbox.confined`: the
  Landlock launcher with a parser seccomp filter): it can no longer read `/proc/1/environ` or
  the web process's environ, where the keys are, or open an INET socket. `ops sandbox-probe`
  checks it from such a child and fails when it can (`pid1_environ_readable`,
  `parser_child_inet_socket`). LibreOffice is given its build id in the new profile, so it
  starts once instead of restarting itself. A confined child that runs too long or is cancelled
  is stopped through its launcher, which reaps what the program started, and a program killed by
  SIGKILL is reported as killed (the launcher had exited 125). The HTML of every `tests/fixtures` PDF and a Word
  file is byte-identical before and after.
- A conversion killed from outside twice (the host short of memory for other work, an operator,
  a stop) ends `conversion_interrupted`, said as on our side and offered "Try again" with the
  finished steps kept, instead of `conversion_oom` ("split it", no retry). `conversion_oom` stays
  for the child's own memory cap, and for the kernel's OOM killer taking it on both runs.
- The owner and the user can see a stuck queue. `/status` has a "Conversions" line from the
  worker's own word ("Running", or "paused by a problem on our side"), and a waiting or converting
  document's page says the same while it lasts. `/healthz/ops` (and so the uptime email) also
  fails when a document that could start has waited 30 minutes or more than 3 stopped on our
  side in an hour; `/admin` shows both numbers. The uptime workflow fails from day 51 without a
  commit, before GitHub turns its schedule off at 60.
- Nothing waits on the database without an end. On Postgres a connection is given up after 10 s,
  TCP keepalives find a dead one within about a minute, a row lock is waited for 15 s
  (`lock_timeout`) and a transaction left idle is ended after 10 minutes. A worker whose loop
  shows no life for 6 minutes ends its process (`worker_stalled_exit`) so the host restarts it
  and the running job is queued again. The job page makes a stale file again with no lock held
  and stores it only if no review write came meanwhile. A revised upload's region comparisons
  are drawn before the result's transaction, with the lease kept, not under the job's row lock.
  On SQLite a read that asks for a row lock begins with `BEGIN IMMEDIATE`, so two review tabs
  that change different items both save (one was lost before).
- The whole-service storage cap counts the database, not only the uploads: every table, results,
  step records, events and documents the purge has not yet deleted (`pg_database_size`, with the
  room a purge freed inside the upload tables left out; on SQLite the file less its free pages).
  The default stays 2000 MB, now written as 40% of the 5000 MB volume, because the daily backup
  check restores a second copy on it. `/admin` calls the line "Database size". The restore
  runbook is six numbered steps into a new database (drill: not yet done), and no longer says to
  pipe a dump into `$PGURL`, which is the live database.
- The page reader's answer is parsed and built without silent loss: words between or
  after blocks are kept as paragraphs; `<iostream>`, `vector<int>` and any tag but an inline one
  inside code are text; every dropped element leaves a doubt mark; `data-kind` is allowed on a
  note paragraph; blocks in a list item, definition or cell keep their own place (code, a table
  or figure after the item's words, a display that ends an item as a display, a cell's paragraphs
  a space apart); a plain table in a described figure is a table after it and the figure keeps its
  description; a figure's other parts are lines of its long description; a caption beside its
  table or figure is its caption. Words outside the answer's wrappers, a missing or unreadable
  report and a figure table with no grid now reach the page record and the existing
  omitted-words note (a fenced report is read). The 39 recorded answers build to the same
  elements except one figure long description, whose table cells now have spaces between them.
- The ink omission check runs on pages the page reader read from their picture alone:
  `image_page.omitted_regions` takes the blocks' boxes and is the one check both routes call.
  On reader pages a region is counted (`ink_regions`, `ink_unjudged` when a block has no box)
  and gives the existing optional omitted-words note; `READER_INK_CHECK_REQUIRED = False` keeps
  it from being a required decision until `scripts/page_reader_ink_replay.py` ($0) shows at
  least 2 of the 3 OP-46 loss blocks caught with at most 2 false flags on the 14 clean pages.
  `IMAGE_PAGES_OMISSION_CHECK` switches it on both routes; `scripts/image_page_omission_replay.py
  replay --reader` replays a recorded set with the page reader on and prints the reader pages
  checked, not judged, flagged and their regions.
- On a page the page reader read, layout's notices bound to layout's elements (a footnote, a
  code block) are let go of with those elements. The reader numbers the page's elements again,
  so a footnote notice fell on whatever now had its id: a body paragraph was written and
  announced as a footnote (`run.py`; the review re-render and the combined file read the same
  notices from the result).
- A page marker comes once per page in a nested list over a page break (numbered questions
  with lettered parts). The lists nested in an item were written before the item asked for its
  marker, so "Page 1" and "Page 2" were each said twice and the EPUB page list named them twice
  (`assemble.py`, `lists`).
- The Word file no longer numbers a list whose items print their own markers: an exam option
  was read "2. (B) Mitochondrion". The list stays a Word list (indent, list semantics) with a
  numbering that writes nothing (`export_docx.py`, `_unnumber`); HTML, EPUB and Canvas already
  hid the browser's number.
- A unit or species before a bracket in a quantity is multiplied, not applied: MathCAT read
  "4.7 g K (1 mol / 39.10 g)" as "cap k of"; an invisible times now stands before the bracket
  ("cap k times"; 4 of 4 conversion lines in r15). Function names keep "of"
  (`mathml_shape.mark_quantity_products`).
- A degree sign and its scale are one unit: "25 °C" was read "25 cap c pre super degrees" by
  MathCAT and is "25 degrees celsius"; a degree on an empty base goes onto its number
  (`mathml_shape._fold_degrees`).
- Units carry `intent=":unit"` on the page where our own reading says a unit's name, so MathCAT
  says "metres divided by seconds squared", "newtons" and "kilo-grams" instead of "m divided by
  s squared", "cap n" and "kg"; a token our reading says as a letter is not marked ("0.12 mol K",
  moles of potassium, stays "moles cap k" and is no kelvin) (`speech.unit_tokens`, written by `safe_html.sanitize_mathml`; dropped in the EPUB, whose
  schema refuses `intent`). 33 of 326 corpus equations read better in MathCAT; our own reading
  is unchanged on all 326.
- Letters an invisible times parts are not joined into one name: `m⁢s^{-2}` was "per
  millisecond squared" and is metres per second squared (`mathml_shape._join_names`).
- A table with no caption has a name a screen reader can tell apart: the part of a table that
  goes on from a captioned table on the page before is "<caption>, continued", any other is
  "Table 2 of 4", counted as sidebars are (`assemble_tables.table_names`). Before, every one
  was "Table", or had no name when it was narrow.
- A blank in a table cell or a caption is said "blank" with its underscores hidden, as in a
  paragraph (`inline_text.render_words`, `table_html.content`): a matching exercise in a table
  was read as raw underscores.
- Every spelling of a formula is the same MathML with the same `intent`: `\mathrm{H}_2\mathrm{O}`
  had no `intent` and a group round each letter while `\mathrm{H_2O}` was `:chemical-formula`,
  likewise `\mathrm{CO}_2`, `\mathrm{SO}_4^{2-}`, `\mathrm{NH}_4^+` and `\mathrm{Na}^{+}`
  (`chem_mathml._ungrouped`, before the evidence check). A count of 0 or 1 is no evidence
  (`\mathrm{H_0}` and `\mathrm{B_0}` lose a wrong `:chemical-formula`), a degree sign is no
  nuclide prefix, and a formula in a subscript makes no `intent` (`\mathrm{P}_{\mathrm{H_2}}`).
  On the 163 fixture readings 3 gain `intent` (carbon-12, uranium-235, sucrose with braced
  counts); our reading and MathCAT's are unchanged on all.
- An upright or italic letter with a letter subscript keeps its subscript: `\mathrm{K_a}`,
  `\mathrm{T_c}` and `\mathit{v_x}` were written `<msub><mi>Ka</mi></msub>` (a script with no
  subscript, read "K a") because the name join ran inside the script; it now runs in rows only
  (`mathml_shape.normal_form`). No equation of the 326 on the fixture pages or the 163 LaTeX
  readings has the shape.
- The summary of a figure's description says which figure when the figure has no number:
  "Description of figure 2 of 3" (or "of the figure" when it is the only one), so a list of
  buttons tells them apart; numbered figures keep "Description of Figure 2.3".
- The job page's step that reads whole pages says "Read the pages", not "Read the scanned
  pages": it reads typed pages too.
- A PDF of only scanned or handwritten pages sent without "Convert scanned or handwritten
  pages" is held, not refused, and its page converts it with one button that reads the pages:
  the file is never asked for again. Where it cannot be held (a revised version, over the limits
  for one document, no room for waiting files) the refusal stands. The waiting-file lists say
  which files wait for a choice about their scanned pages, not "too large".
- A finished document whose scanned pages were kept as pictures because the box was not checked
  has a button, "Read the pages kept as pictures", in place of "Upload it again with the box
  checked": the same job goes back in the queue with the box checked, with its decisions kept,
  none of the day's pages counted (the file was counted at its upload and is not sent again) and
  a spending limit of its own, as "Convert it again" has. It is offered once.
- A document that stopped because every page is scanned or handwritten (one the upload could not
  tell was) offers "Read the pages" in place of "Upload it again with the box checked": the same
  file is converted with the box checked, and its pages, given back when it stopped, count again
  as for an upload. A review card's reason for a page kept as a picture names that button where
  scanned pages are read when asked for, and no longer says to upload again where they are not.
- A page a job asked to be read from an image that stayed an image is said to be not read this
  time, with why, on the review card (both views), the job page's note and "Not handled" lines and
  each item's reason; "This tool does not convert scans" is left to jobs that did not ask. Where
  another try may read it (a refusal, an unusable answer, a timeout or a service error), the card
  and the job page offer "Read the pages again", the job's try for what was not converted.
- A file of a type the upload does not take is told what to do with it, by its kind, both when
  it is chosen and when the server refuses it: a .doc is saved from Word as a .docx (where Word
  files are taken) or a PDF, slides are saved as a .pptx (where taken) or a PDF, plain text is
  printed to a PDF, and pictures go in one PDF, with "Convert scanned or handwritten pages"
  where that is offered. One table gives every step. A password-protected or old Office file is
  told the same.
- The upload details, /limits, the guides and the privacy notice name only the Office kinds
  this installation converts: one with Word and no PowerPoint converter no longer says
  PowerPoint files become a PDF. Where a Word file is read from the file itself, the form now
  takes a .docx even without LibreOffice.
- A page that polls (the job page, My documents, a course, a batch, the parts preview) and
  meets an ended session now remembers where it was: the sign-in page says the session ended,
  and signing in again goes back to that page, not to My documents.
- A poll that fails (no network, or a server error) is no longer silent: the page says, in its
  live region, that it could not check for news and will try again, and the notice goes when a
  poll succeeds.
- The demo's skip link is the first stop again and sits in a banner landmark: the demo note
  (`demo build` and `demo rerender`) goes in after it, not before it. The stored demo is
  edited to match; its content is not converted or rendered again.
- An emptied title says what it does ("An empty title uses the file's own title: …"), not "The
  title is already set to that."; an emptied contact line with none stored says it is already
  empty.
- A draft's "Draft: N decisions are still open. Not for students." line is the first thing
  inside the file's `main`, after the skip link, not outside every landmark (the student
  preview, every draft download and `convert` of a draft). It is added as the file is served
  or written, so no stored file changes.
- The page order step no longer asks about the pages the page reader takes: the reader builds
  them from their text layer and picture, not from layout's order. A page the reader took and did not build is asked after the reader, and layout runs
  once more only if it is answered. Pages are asked as soon as their picture is drawn. A reader
  page's route is now read from layout without the model's order: on the committed corpus one
  page went from R1 to R2 (the reader took it either way) and lost its "read from a picture"
  note, as a typed page whose words were held against its text layer does.
- A page reader answer that ran out of room has its two halves read at the same time.
- Requests sent together on a prompt the provider's cache does not hold (not sent in the last 4
  minutes) wait for the first one's answer to begin, at most 30 s, so the prompt is written to
  the cache once instead of once per request (Anthropic client).
- Review screen: a figure with no alt text that is not decorative has nothing to accept. Accept
  is no longer offered or taken for it (it kept the figure as a picture marked "Not converted"
  without the tick "Keep without a description" asks for); "Save and accept" is the one filled
  button.
- Review screen: the page pane scrolls and the page picture keeps at least 60% of it, so the last
  marks of a busy page can be reached; the marks as a list are folded under the picture.
- Review screen: each decision's choices come after the picture, reading and fields they decide,
  so the bar stays in view while you type (figure, equation, text, heading, group and table
  cards).
- Review screen: a small figure is drawn up to twice as large in its card; a whole page is not
  repeated in its card; the "In words" part is left out of figure and page cards with no reading.
- Review screen: keyboard shortcuts are one closed "Keyboard shortcuts" disclosure in the header,
  remembered open or closed, and not shown once every decision is made.
- Review screen at phone width: no empty band under the header (the bottom padding is for the page
  body only).
- Document page: the title, one muted line (file, version and date), then the status box with
  the next step ("Review N decisions" or "Download the HTML file") at the end of its row; the
  retention line and the exam choice are in "Settings and sharing" (the retention line stays
  under the status box when the document is deleted within six hours).
- Document page: the cost line ("Converting this document has cost ... in all") is on the
  document's Record page, for the owner only, and not printed.
- Document page: one filled download button; the other formats are one plain list of links with a
  note each, and "(recommended)" is said in words instead of a tag.
- Document page: a notice that repeats on several pages is one line naming the pages, each a link.
- Document page: prose, forms, the status box and cards are one 48rem column; summary lists are
  plain (no tinted tiles, values in normal weight); the decision card has no shadow.
- Converting, Waiting, Stopping and Canceled are drawn in ink; the warning colour means only
  "needs you". Progress bars use the accent colour.
- Cancel on a converting document says "Stopping. Your file is kept." as a neutral notice, and the
  elapsed time and steps are hidden once it is stopping; a waiting or converting document has one
  "Delete this document" link under Cancel instead of a delete section.
- Review screen: a table with no header cell that the check judged not a table of data (a matching
  exercise in two columns) has "This grid is not a table" as its one filled choice, before the
  header choices; its finding offers the same choice instead of "Change the table".
- Review screens, messages, the record and the "who receives the pictures" list call the model
  "the tool" (and its other reading "the second reading"), never "the reader" or "the page
  reader". What is sent and to whom is unchanged.
- Review screen: writing on a converted page that the reading left out has its field labelled
  "What the writing says", shows the part outlined among the lines around it, keeps "Save and
  accept" as the filled button, and its other choice says that students get a picture marked
  "Not converted" that a screen reader does not read. Real figures keep "Alt text".
- Review screen: a paragraph or list item whose answer options ran together lists the parts the
  split would give and has "Split into one part per option" as its filled button (the page tools'
  split, in one step). "Looks right" says students get the text as the PDF has it, and a list
  item no longer offers "Keep the original", which gave students the same file.
- Review screens: an optional note the tool accepted has a "Looks right" button that records it
  as checked, and the optional list says "N of M notes checked" with the count the document
  page's "notes not opened" comes from (`triage.review_load`); the page notices are counted apart,
  so the three screens no longer give three numbers for the notes.
- Review screens: checking or saving an optional note (anything that is not a decision) keeps
  the reviewer on its page, on the next note there nobody has checked, else on the same item; it
  used to jump to the first open decision or the finished panel. The list view does the same.
- Review screens: "You changed the alt text" and the other unsaved-change refusals name the save
  button the card shows ("Save and accept", "Save changes" or "Save edit"), and the keyboard
  shortcut list names the item's own accept button ("Looks right", "Accept").
- Review screen: the finished panel links to the next document that needs a decision, the one
  "Review next" on My documents opens.
- Review screens: the status line above a decision keeps the height of the "Accepted … Undo"
  notice, so the buttons do not move after the first decision; on the list and bulk screens the
  picture and proposal take the page's width instead of a 75-character column.
- Accept many at once: each item has a checkbox, ticked by default; only the ticked ones are
  accepted, none ticked accepts none, and the button reads "Accept the ticked alt texts".
- Review screen: the list of a page's marks under the picture is gone, and the page's notes
  (the reader's notes and the checks against the PDF's text) follow the page pane instead of
  sitting inside it. On a page of twenty marks the pane ran past the window and its text was
  painted over the footer, so a focused footer link could be hidden (WCAG 2.4.11); each mark on
  the picture is already a named link.
- Forms: the "There is a problem" summary and the out-of-date-page notice no longer carry
  `role="alert"`. They take focus as the page loads, which reads them; the alert as well could
  make a screen reader read them twice. Every page with a form error has it.
- Review screens: the alt text and description hints no longer say "(this has N)". The count was
  fixed when the page was drawn, so it was wrong as soon as the text changed; the field's
  1,000-character limit and the checks on save still apply.
- A heading, a table or a figure caption whose words the finished page lacks is a required
  decision with its notice, as a paragraph or list item already was: the conservation check
  found them and then dropped every kind but those two. The heading, table or figure keeps its
  own card. The wording of the decision and the notice no longer names the kind.

### Removed, and changes to tests and docs

- The Google Cloud Run path is gone: `deploy/`, its tests and fake `gcloud`,
  `python -m readablestem.ops.limits`, and its steps in `docs/deploy.md`, which keeps the settings,
  spend limits, sizing, sign-in clients and roll-back rules. Railway is the only deployment; the
  offices page's "how to deploy it" goes to `docs/deploy-railway.md`, and the `Dockerfile` still
  builds a copy of your own.
- The HTTP cron route `POST /internal/cron/aggregate-and-purge` and the `CRON_TOKEN` setting are
  gone: production's cron service runs `readablestem ops cron`. The name stays in
  `.railway/railway.ts` until the next release, because the release before this one does not start
  without it.
- Tests: fixtures no test reads are gone (seven handwriting PDFs, three golden pages, the Beamer gold
  files and deck), with the code that built them.
- Tests: accessibility scans and a reflow check that another browser file already makes are gone, and
  the accessibility report draft names the files that remain.
- The accessibility report draft no longer says text spacing (1.4.12) is supported: no test applies
  the override, so it is "Not yet evaluated".
- Tests: a paid live test with its own client, a strict xfail, a result stored by pipeline 0.2.0, a
  copy pin and a test that skipped without the network are gone.
- Tests: the axe scan of code, definitions and contents has the `browser` marker, so it runs; the
  checks that no address is in the session cookie decode the cookie first.
- The class link (a public address for a published student page, switched off since it was built)
  is deleted with its setting `FEATURE_CLASS_LINK`. Its table `job_links` stays until the next
  release's migration drops it; `alembic check` leaves it out (`web.database.TABLES_WITHOUT_A_MODEL`).
- A zip of several documents (switched off since it was built) is deleted with its setting
  `FEATURE_BATCH_ZIP`. The batch page stays for uploads of several files.
- `docs/web.md` no longer repeats what each migration did; the migrations say it.
- Styles no page uses are deleted from `app.css` and `tokens.css`.
- Unread fields, parameters and constants of the web code are deleted, and the reasons a page or
  picture is kept as an image are listed once (`pipeline/page_type.py`).
- `latinmodern-math.otf` (733 KB) moves to `scripts/assets/`: only two scripts read it, and the
  site served it for nothing.
- The IndexNow key and the address that served it are deleted.
- `readablestem ops report` is deleted; the table it read (`error_aggregates`) stays.
- The Word and PowerPoint counts no longer hold `units` and `units_exact`, which nothing read.
- The finished real-world research scripts (selecting, registering, running, comparing and
  reporting the arXiv sets, and the gap tables) and the figures v2 draft are deleted.
- The layout and runtime benchmarks and the design screenshot script are deleted.
- The interim held-out report is reproduced at the tag, with the tag's own command; its CI job and
  its make targets here are gone.
- Twelve functions nothing called and the `parse` command are deleted. `ops export-opted-in`, the
  one way to look at uploads people opted in, stays and is now in docs/operations.md.
- The small eval commands nothing ran (`eval prune`, `gold devset summary`,
  `eval equations --self-check`) and the retired settings no gated report names are deleted.
- The proof engine, its chatbot, parser and statistics modules and `eval invented` are deleted:
  only the pipeline at the tag `proof-heldout-2026-10` can replay the recorded run. `make proof`,
  `make proof-sources` and `make proof-live` say so and name the tag; `make proof-check` still
  checks the pins and hashes on every commit, and CI still replays at the tag weekly.
- Removed the setting `EQUATION_FILE_FACTS` (off in production, never on) with everything only it
  used: the module `pipeline/file_account.py`, the prompt `equation_file` and two stored equation
  fields. Conversion output is unchanged.
- Removed the setting `TABLE_FILE_FACTS` (off in production, never on) with everything only it
  used: the list of printed words sent with a table, the prompt `table_facts`, and the rule that
  sent a very large table to the cheap model alone. The vendor document no longer mentions it.
  Conversion output is unchanged.
- Removed the setting `FIGURE_LABELS_ALWAYS` (off in production, never on). The prompts it could
  turn on for every figure stay in use where they already were: a box with typed words the main
  model called no equation. The eval guard now asks for a figure measurement when one of them
  changes. Conversion output is unchanged.
- Settings with one value are now constants or gone: `ANTHROPIC_EFFORT_EQUATION`,
  `ANTHROPIC_EFFORT_FIGURE` and `ANTHROPIC_EFFORT_PAGE_ORDER`, `PAGE_ORDER_MODEL` and
  `PAGE_ORDER_MAX_OUTPUT_TOKENS`, `ACCEPT_CONFIDENCE_BY_MODEL` and `PAGE_IMAGE_CACHE_MB`. The
  requests, the accept bar and the size of the page picture cache are what they were. A report
  made before still counts as made with this code's settings (`eval/gate.py`, `RETIRED_FLAGS`),
  except that the page order's output limit is now a recorded constant.
- Removed the settings `FEATURE_TABLES`, `FEATURE_LONG_DESCRIPTIONS` and
  `FEATURE_NOTATION_MEMORY`: all three are on in production and are now always on, everywhere.
  Gone with them: the paths that ran with one of them off, the environment rows and the checks
  that compared them with the site's pages. A development or CLI run now rebuilds tables, writes
  long descriptions and uses course notation as production does. Production output is unchanged.
- `MODEL_PROVIDER` defaults to `anthropic`, the production value (it was `openai`): a run without
  the setting needs `ANTHROPIC_API_KEY` and has the Anthropic allowance a page.
- Comments and guides that told the history of deleted steps (the flag policy, the page math
  pass, the page witness, the second automated check, the page classifier's versions) are gone;
  the measurements stay in the eval notes and the decision records.
- The version history in the comments of `pipeline/run.py` (380 lines) is gone; this changelog and git
  (`docs/history.md`) have it. What it alone said about rolling back past 0.5.12, 0.5.17 to 0.5.28 and
  0.5.29 is now in docs/deploy.md, "Roll back".
- Layout code nothing used is gone: a list of pages only a test read, arguments with one value,
  a probe mode nothing started, and comments about how rules came to be. Conversion output is
  unchanged.
- Docs: finished measurement reports and the release notes before 0.5.30 are out of the tree, with the
  measurement stories inside the guides that stay (`eval.md`, `chemistry.md`, `steps.md` and others);
  `docs/history.md` says what each found and how to read it in git. No setting or limit changed.
- Docs: the Railway guide gives production's rules instead of the story of the first deploy, with one
  memory recommendation (no limit, or 4 GB). The page for accessibility offices links to that guide.
- `/limits` links its older results to `docs/results.md`. Its numbers and wording are the same.
- The page reader's four settings are in `.env.example`. The make targets `sync`, `heldout-pdfs` and
  `proof-add-parsers`, which nothing named, are gone; the commands they ran are not.
- Docs: `layout.md`, `tables.md` and `eval.md` state the rules the code follows and the known limits;
  what each rule changed when it was added is in git (`docs/history.md`). Three data files nothing
  reads are gone: `table-search-seconds.json`, `pen-truth.json` and `pictures-corpus.json`.
- The README's table recall on real documents is the second held-out set's: 0.948, 55 of 58 tables (was
  0.56, an older development figure).
- Reading Beamer source (`FEATURE_BEAMER_SOURCE`, never on in production) is removed: a LaTeX slide
  deck's source is always refused with "Upload the compiled PDF". A deck's PDF converts as before.
- The setting `MATHML_ALTTEXT` (off by default, never on in production) and what it wrote are
  gone: an equation's `<math>` carries no `alttext`, as before. The rules of the spoken reading
  and of the MathML's shape moved from `docs/mathml-alttext.md` to `docs/output.md`.
- A stored figure no longer repeats its data basis under the two older names
  (`data_values_from_text`, `data_table_added`); they are still read. docs/deploy.md says how far
  back a release can be rolled back.
- Two stored fields nothing wrote are gone: `Element.colour_runs` (colored passages are counted,
  as before) and `Fix.escalation`. A result stored with either still loads.
- `MODEL_ANSWERS_REKEY`, `eval pipeline --answers-rekey` and `corpus_refresh.py --from` are gone: a
  file of recorded answers from before 2026-11-11 is no longer read through its older keys.
- Constants, counters and stored fields nothing read are gone. A page's stored type no longer
  holds `ink_rows`, `ink_repeat_share`, `ink_pen_share` and `ink_size_twins` (the classifier's
  rules still use the values; older results load, and the four keys are ignored). The regression
  gate no longer guards `heading_step.ACCEPT_AT`, a threshold no step used. The Word reader
  returns its reading only, without the counters beside it. Among the rest: `HANDLED_CODES`,
  `BANDS`, `KEPT_REASONS`, `REFUSAL_CODES`, `FAILURE_CODES`, `STOP_CODES`, `PROMPT_SHA10`,
  `LAYOUT_SESSIONS`; the dates and the source of the price table are now in its comments.
- Stored fields only a test read are gone: `Check.added_on` (with `html_checks.RULE_ADDED`) and
  `ImagePagesSummary.left_typed`. New results no longer hold the keys and older ones load as
  before. The constants only a test read went with them
  (`triage.CLASSES`, `ABOUT_WORDING`, `LONG_PROMPT_VERSION`, `EXAM_PROMPT_VERSION`,
  `DARK_BACKGROUND`, `chem_check.STATES`).
- Arguments no caller passed are gone: `of_result(version=, with_checks=)`,
  `text_layer_style(regular_letters=, course_bold=)`, `export_docx(pandoc=, timeout_s=)` (the
  program is the `pandoc` on PATH), `export_epub(identifier=, modified=)`,
  `probe_pages(budget_s=)`, `image_page_vector.analyse(budget=)`, the `pad` of `picks`, `picks_in`
  and the ink's `region`, `intake.inspect(limits=)`, `latexml.convert(html5=, limits=)` and
  `pandoc.read(limits=)`.
- `run.PipelineOutput` is gone: `convert_pdf` and `convert_source` return a `ConversionOutput`,
  and the static checks are on `result.html_checks`, where they already were. The conversion
  child no longer sends them twice. Reads that allowed for a layout, a prompt or a setting
  without the field (`getattr` with a default) are plain attributes.
- `classes.txt` (100 KB), the class audit of the outline glyph table, no longer ships in the
  package: `scripts/build_outline_table.py --audit FILE` writes it.
- CI, the Makefile and CONTRIBUTING.md no longer pass `--all-extras` to `uv sync`: the package has
  no extra left since the tracing extra went.
- The second automated check is deleted (ADR 0005, superseded): the OpenAI Decisions check, the
  Claude check, their daily canaries and `ops decisions-canary` / `ops claude-canary`, the 14
  `DECISIONS_*`, `CLAUDE_SECOND_CHECK`, `CLAUDE_CHECK_*` and `CLAUDE_CANARY*` settings, its prompts
  and `eval/verifier_metrics.py`. It was off in production. Stored results with `verifications`
  and proof recordings with `"t": "verify"` rows still load; those answers are ignored.
- The second maths readers are deleted: `models/math_readers` (the Claude, OpenAI and local
  TexTeller readers), the step that compared their reading with the page's
  (`pipeline/image_page_reconcile.py`), the 12 `MATH_READER_*` and `IMAGE_PAGES_SECOND_READER*`
  settings, the Dockerfile's `INSTALL_MATH_READER` stage and `docs/math-readers.md`. They were off
  in production. The one-click choices for a doubtful symbol on the review card stay (the page
  reader names its own doubts); a stored result with `image_pages.second_reader` still loads.
- Langfuse tracing is deleted: `observability/tracing.py`, the tracer passed through the
  pipeline, the worker and the CLI, the `TRACING_ENABLED` and `LANGFUSE_*` settings, the
  `tracing` extra and the 14 packages it locked. It was off in production. The privacy, security
  and offices pages name the model provider and Railway only, as they did in production.
- The colour switch is deleted: `FEATURE_COLOUR`, `ConversionOptions.colour`, the `tc-` colour
  classes and their CSS (`student_sheet.colour`, `contrast.with_contrast`), the
  `html.text_contrast` check and the `colour_reference` notice. It was off in production.
  Coloured passages are still found and counted (the `colour_used` notice; the LaTeX reader now
  counts them as it reads), and a stored result with `colour_runs` still loads; they are not
  written.
- The worker as its own service is deleted: `WORKER_MODE`, `WORKER_SLOTS`, the
  `readablestem worker` command (`web/worker_service.py`) and the `ops_heartbeat` rows it shared
  with the web process (`web/worker_rows.py`). It was never deployed; the worker is the web
  process's thread, as in production. The `ops_heartbeat` table and the backup and cron
  heartbeats stay; old `worker.*`, `provider` and `sandbox` rows are ignored.
- The say-once measure and the shadow helper are deleted: `pipeline/say_once.py` (with the words
  and set-aside ink layout recorded for it on every page), `pipeline/shadow.py`,
  `eval/say_once_report.py`, `eval say-once` and `docs/eval-say-once.md`. The measure ran in
  shadow and changed nothing. The conservation check stays and still records a skip as one
  `failed` step fact (`job_shadow` now logs `failed` only); its word folding moved into
  `output_audit`. Stored step facts with `same`/`differs` shadow rows still load.
- 34 finished measurement scripts are removed from `scripts/` (the `dev_*`, `eq_*`, `handwriting_*`,
  `heldout_*`, `image_pages_*`, `figures_v2_build`/`_pool`, `fresh5_report`, `outline_labels`,
  `tables_label`, `page_type_corpus_compare`, `chem_check_replay`, `make_social_card` and two
  `realworld_*` ones), with their tests (`test_handwriting_own`, `test_handwriting_copy_set`,
  `test_fresh5_run`, `test_gold_figures_v2`, the outline-label cases of `test_openstax`), what only
  they called (`eval/outline_labels.py`, most of `gold/figures_v2.py`, `run_record.sealed_reason`,
  `uploads.inspect_pdf`) and six data files only they read. Git keeps them at bfe933e8. The six
  registration-hashed scripts are frozen: ruff skips them. Scripts committed with a registration
  that could not be checked stay for now (`scripts/README.md`). `image_page_omission_replay.py`
  stays: the page reader's ink check waits on its `replay --reader` measurement.
- The eval commands of finished measurements are removed: `eval sample`, `calibrate`,
  `figures-spotcheck`, `parsing-bench`, `pictures` and `classes` (`eval/sample.py`,
  `calibration.py`, `figures_spotcheck.py`, `olmocr_bench.py`, `proof/parsers/runners/olmocr_check.py`;
  the `pictures` counts stay in `eval outputs` and the scorers stay in `prose_classes`), the five
  `python -m` one-offs (`eval/bold_letters`, `structure_check`, `table_search`, `notation_flags`,
  `page_types`), and the dataset builders `gold devset select/build` (`gold/devset_build.py` and
  the page classifier of `devset_classify.py`) and `gold layout draw-*/register/sample/agreement`
  (`gold/layout_sources.py` and the builders of `gold/layout_gold.py`). `gold devset
  summary/verify`, `gold layout verify`, `eval bar`, `outputs`, `order` and `ledger` stay. Their
  tests go (`test_eval_calibration`, `test_eval_figures_spotcheck`, `test_bench_adapter`,
  `test_eval_notation_flags`); the writers the dev-v2 test fixture needs moved into
  `tests/devset_support.py`. Git keeps them at bfe933e8.
- CI runs less on each pull request. The 3.14 `static` leg and CodeQL run on `main`, weekly and by
  hand (`ci.yml` gains a Monday schedule); `proof.yml` no longer runs on a pull request, and
  `tests/test_proof_interim.py` is marked `slow` so the main suite skips it while proof.yml's
  `interim` job runs it with `-m slow`. The `latex source` job is folded into the workflow suite
  job, which already installed LaTeXML and bubblewrap (sandbox probe and source tests, with
  `READABLESTEM_REQUIRE_SANDBOX_TESTS=1`). The `make site` job is removed: `tests/test_site_build.py`
  now builds the site twice and compares the bytes, and the `docker` job runs `site/build.py`.
  `eval-live.yml`, the weekly paid run, is deleted with its test; the five `baseline-*.json`
  files stay (the gate and docs/eval.md read them). docs/development.md's CI section says what
  runs where.
- Tests: the equation, figure, table, notation and style step tests run the production model
  router; the stand-in written while the router was a stub, and its 21 fixtures, are gone.
- Tests: 177 test helpers, fixtures and constants that nothing used are deleted (about 1,200
  lines, with the imports only they needed), and `tests/test_model_cost_levers.py`, which held
  no test. The collected tests are the same 3,651.
- Tests: `tests/test_steps_support.py`, which holds no test, is `tests/steps_support.py`, as the
  other support modules are named.
- Tests: the upload, batch and read limit tests reach their limit with a limit of 1 or 2 and 2 or
  3 uploads or reads instead of 10, 15 or 30. The 86 parametrize decorators with one value are gone, the
  value set in the test, and the branches they left dead with them, among them the text-spacing
  branch the browser reflow tests kept switched off: no test applies the WCAG 1.4.12
  text-spacing override (none has since November), and the docstrings that said so are fixed.

## Pipeline 0.5.35, render 13 (2026-12-14): one layout, switched-off passes removed, table searches that could not be made are said

- Layout reads one way, the way production has read since 0.5.22. The six layout switches
  (`LAYOUT_DISPLAY_GROUPING`, `LAYOUT_INLINE_JOINS`, `REGION_TREE`, `LAYOUT_JOIN_PANELS`,
  `LAYOUT_FIGURE_ART`, `LAYOUT_MATCHING_UNDER`) and `FEATURE_LAYOUT_MODEL_ORDER`,
  `EQUATION_LINE_CONTEXT`, `EQUATION_GLYPH_CHECKS` and `EQUATION_GLYPH_RECONCILE` are deleted
  with their off branches (the single-gutter reading order with them): `config.py` and
  `layout.analyze` defaulted them to off while production ran them on, so about 50 test files and
  three evals measured a layout production had stopped running. Also deleted: the stated-groups
  reader nothing called, dead fields and constants, 16 unused re-exports; the readers of a cached
  page share one helper. Conversion output is the same (73 of 73 corpus uploads, byte for byte).
  The headings eval, the tables eval in local mode and the bold-letters eval now read the
  production layout, so their records are made again and their numbers are not comparable with
  the ones before. Two tests of live rules fail under the production layout and are marked, not
  weakened: a ruled table of steps with no row rules is read column by column
  (`test_layout_column_order`), and a page of 40,000 separate dots takes about 260 s against a
  180 s bound (`test_layout_pathological`); both were so before, hidden by the off defaults.
  `eval gate` does not call a report stale for naming a deleted setting at the value the code
  now always uses (`RETIRED_FLAGS`).
- One live layout step changed, not a deleted off branch: two display-equation rules (a
  numbered line that is mostly maths, a set-off line that is mostly maths) counted a line's
  maths against an empty document, so on a TeX-made page they did not use the word rules the
  rest of layout uses there. Both now get the document. Measured: 0 differences on the corpus
  (987 PDFs, three variants each) and on 49 public fixture PDFs, where the two rules fire 38
  times.

- The second text-layer aligner is deleted: `pipeline/page_align.py` and `page_check_maths.py`,
  the report-only `PageChecks` record (`DocumentResult.page_checks`, its flag kinds), the
  `Reading` and `Frame` copies of the reader's answers (`Built.readings`, `Piece.unread`), the
  rule data of `layout.check_page`, and the `keep_upright` argument of `safe_latex_to_mathml`.
  The text-layer check (`page_reader_layer_check`) stays and keeps its own `unknown()`. Of the
  aligner's flags only the "words left out" note changed a student's page; it is gone, and the
  note for a printed label the build lost (`labels_lost`) stays. A page the aligner flagged and
  the text-layer check did not now carries no omitted-words note. A stored result with a
  `page_checks` list still loads (the field is ignored).
- The page math pass is deleted: the pass and its reconciliation, the layout hook that laid its plan
  over layout (`analyze(page_math=...)`, the row and region fields it set), `PageMathSummary`,
  `ConversionOptions.page_math`, the `page_math` step name, the `FEATURE_PAGE_MATH`,
  `PAGE_MATH_MODEL`, `PAGE_MATH_MAX_OUTPUT_TOKENS` and `ANTHROPIC_EFFORT_PAGE_MATH` settings, its
  prompt, the "pictures of whole pages that hold math" row of what is sent (the page reader's row
  covers typed math pages), `scripts/dev_spans.py`, the `--page-math`, `--page-math-tokens` and
  `--no-agreement-lift` arms of the real-world scripts, and the tests. It was off in production.
  `PAGE_MATH_AGREEMENT_LIFT` is gone as a setting and stays on as plain code: agreement of the
  crop's reading with the page reader's raises the confidence. A stored result with a `page_math`
  summary still loads (the field is ignored). No output changes.
- The page witness is deleted: the pass, its reconciliation, the `FEATURE_PAGE_WITNESS`,
  `PAGE_WITNESS_*` and `ANTHROPIC_EFFORT_PAGE_WITNESS` settings, its prompt, `Element.witness_*`,
  `PageWitnessSummary`, the `page_witness` step name and the review source of that name, and the
  three review sentences only it could raise. It was off in production and its one measurement
  found no gain. The other reading on the review card stays: it is the page reader's reading and
  the crop's, where they differ. A stored result with `witness_*` fields still loads (the fields are
  ignored). No output changes. `scripts/eq_dev_run.py`, the runner of that measurement, is deleted
  with it.
- Wave 18, cleanup 4: switched-off passes go, and two silent faults are fixed. Removed, each
  off in production and in the code defaults, so no upload's output changes: `recrop`'s `kinds`
  parameter and `parse_answer`'s `vocabulary` parameter; the scan OCR-layer check
  (`SCAN_LAYER_CHECK`, the `image_page_layer_differs` notice); the image-page second reading
  (`IMAGE_PAGES_SECOND_READING`, its prompt and its three notices; the second reader stays);
  the page audit (module, eval, `eval page-audit`, `PAGE_AUDIT_*`, `PAGE_CHECK_SIGNALS`, prompts,
  cost lines); the vector sharp crops (`IMAGE_PAGES_VECTOR_CROPS`; the vector checks stay).
  `FONT_CODE_TABLES` and `CONTENT_RUNS` are constants (on): their off paths go. Fixed: a table
  search that cannot be made (no detector, a page of over 30,000 drawn items, a search that
  raises) is now counted like a time-budget refusal, so the page carries `tables_not_searched`
  and the job is held back from "Ready" (before, such a page read as plain text with no
  word of it); the sentence no longer says the time ran out. A page layout read no text on (it
  is only its picture) and a page read from its picture do not carry the notice: they have no
  text of layout's a table could be lost in. A table cell the model writes as
  `$$x^2$$` or `\[x^2\]` is a formula like `$x^2$` (it was unreadable, or text with `$` signs),
  with or without spaces inside the pair (`$$ x^2 $$`).
- The page reader takes a third kind of page, route R3: a typed page with no maths that the text
  layer cannot carry whole. Three reasons, in this order: `typed_figure`, `typed_table` and
  `text_layer_gaps` (a mark for a glyph the PDF has no Unicode value for in the page's text).
  R3 pages are the reader's only with the new setting `PAGE_READER_NO_MATH_PAGES` (default
  off, off in production: no page is routed R3, nothing new is stored and layout reads them, as
  before); with it on they are the reader's as
  typed maths pages are, whatever `PAGE_READER_SCANS` and the job's image-pages option say, a
  page with an R1 reason that also has one of them is taken as well, and a page with maths stays
  R2. The setting has its own privacy row (`page_reader_no_math`, not dated yet, so a production
  start with it on is refused). The request for an R3
  page is the request for an R2 page. On 40 real typed pages with no maths, graded blind, the
  20 with a table or a figure had a serious error on 9 under layout and on 1 under the reader,
  and 5 pages whose text layer had unmapped glyphs had unreadable-character marks under layout
  (213 on one) and none under the reader. `text_layer_untrusted`, the rule that was never
  switched on (`LAYER_GAP_SHARE`), is gone: `text_layer_gaps` replaces it. A page the reader took
  (R2 or R3) whose words were held against its text layer is not "read from a picture"
  (`image_page.held_against_layer`). Owed before it goes on in production: the dated privacy
  notice and the recorded reader answers for the corpus's 25 R3 pages.
- A printed contents list keeps the page numbers of its entries. Layout wrote the entries of a
  contents page with dot leaders as their titles only, so a student told "read pages 381 to 390"
  could not find them: on a measured page of a real typed course, 13 page numbers were lost
  (counted as left out under `contents`). Each entry now ends in its printed page number (arabic,
  roman, "A-3") after a space, as a run of its own (`Run` kind `page`, written
  `<span class="page-number">`), inside its link to the heading; the leaders stay out, and the
  glyph account counts only them under `contents`. Entries found by shape (no leaders) keep their
  numbers as before, now as the same run. No word of the tool's is added.
- A printed list marker set in bold keeps it. An exam page whose right option's marker ("(b)")
  was bold wrote every marker plain, so the page no longer said which option was marked. The
  marker is not in the item's text, so no run covered it: `Element.list_marker_bold` (new, left
  out of the JSON when false) is set by the text pass under the rule of a bold run (all its
  letters bold, and the item as a whole not bold enough to be the block's own style), and
  the list is written with printed markers, `<strong>` inside `<span class="list-marker">`.
- The review screen no longer prints a literal "{count}". 21 of the 65 notice sentences hold it
  (for example "Some text in the PDF ({count} characters) cannot be seen"); the job page and the
  review record filled it by hand, and the review screen's optional rows and the page-mark names
  did not. `messages.explain_notice` now fills it for every caller. Also removed, with no change
  to any page: the two unread `NOTICE_CODES` lists (`core.types`, `source.docx_reader`; a test now
  keeps `page_checks.TABLE` equal to the message table) and the unread route, kind and harm
  fields of the forms registry in `web/forms.py` (the rendered form HTML is byte-identical).
- Code removed with no change to any conversion output or stored record: functions and modules
  only tests called (`render_equation_png`, `cells_from_rows`, `score_chem_latex`,
  `axe_source_sha256`, `gold/figures_v2_table`, `needs_header_ids`, `reset_models`,
  `seccomp.denied_names`, `page_type.document_refusal`), `source/tex_compile.py` and the
  `install_tex_witness` image fact (the profile hash changes), the ink regions and InkML code in
  `ink_strokes`, the unread `StoppingLine.below_total`, and the `raised_by` and `measured_by`
  strings of two tables (now comments). `check_cartridge` moved to `tests/_cartridge_check.py`.
  `scripts/dead_code.py` now counts `src` and `scripts` as callers and not tests, and marks a
  name only tests call; four names stay in its kept list with their reason. The eval gate no
  longer calls a report stale for recording a setting the code no longer has when the setting
  was unset or at the value the code now always uses (`RETIRED_FLAGS`). The CLI
  modules share `cli/args.py` for the error line and the number and date checkers.

- Removed 14 finished one-off measurement scripts that nothing runs (`page_checks_measure`,
  `arxiv_replay`, `stated_measure`, `layout_algorithm_counts`, `reader_picture_tokens`,
  `reader_replay`, `reader_build_replay`, `reader_student_replay`, `reader_figure_replay`,
  `reader_route_counts`, `rw_convert`, `rw_layout_only`, `rw_notation_survey`,
  `heldout_correct_0523`). Git holds them. No conversion output or stored record changes.

- A typed page with maths that the page reader built, and whose words the text-layer check
  compared with the page's own text layer, is no longer presented as read from a picture. Before,
  each such page opened the student file with "This page was read from a picture of the
  original, so small errors are possible", was listed in the about section as converted from an
  image, gave the reviewer an `image_page_converted` notice ("nothing in the PDF can confirm the
  reading"), and gave every block an optional no-text-layer note. On the arXiv corpus paper
  (r17, 8 pages, $0 replay) the 6 typed pages the reader built had 6 false page notes, 6 false
  notices and 46 optional items that were there only for the false note; all are gone (optional
  items 73 to 27; page 1 is routed as mixed handwriting and keeps its note and notice). One
  source of truth: a page read from a picture is one that keeps its original element
  (`image_page.held_against_layer`, `tier_headings`).

## Pipeline 0.5.34, render 13 (2026-12-12): printed values in a figure are content, pictures of tables and writing are no longer dropped silently

`PIPELINE_VERSION` is 0.5.34 and `RENDER_VERSION` stays 13. Two stored check codes are new,
`picture_writing_lost` and `values_printed_unchecked`, and 0.5.33 does not classify them. What
0.5.33 does with them: it fails closed (`triage.asks` asks on an unclassified code and logs an
error; `tier_for` keeps a stored `review="required"`), so a stored lost-writing decision stays
asked and none is lost; a stored `values_printed_unchecked` note (optional on 0.5.34) may read as
asking, with an error logged each time. A rollback to 0.5.33 is allowed; it costs extra required
cards for the chart figures that hold the note, and log noise. The tables and data tables 0.5.34 wrote stay in stored results after a rollback. This follows two independent
reviews of the first forms of these changes (reviews 201 and 203).

- A value the model copied from print in a chart (a data label, a labelled point) is written as
  the figure's data table (`data_basis` `printed`); a value read off positions or gridlines
  stays an optional extra for the reviewer (`figure_details.value_basis`). Where the PDF has text
  in the figure's region that has numbers of its own (at least two distinct ones,
  `LAYER_MIN_NUMBERS`: a caption "Table 2" is no layer), every number must be
  in it; where it has none, the model's word stands
  and the optional note `values_printed_unchecked` says so. For a picture of a table or of writing
  (`TRANSCRIBED_TYPES`) the layer is another case of the same function (`layer_covers`): its cells
  are print, so the text is its layer when it holds at least two of the table's own numbers, or
  when its numbers, a repeated value counted each time, are at least as many as the table's distinct
  ones (a table whose numbers all disagree is held against it; a stray "Page 12" beside a table of
  three numbers is no layer), and then each number must be in the text as often as the table has it
  (a misread value in a 0/1 column is caught); a chart keeps the rule above. `figure_long.md` and
  `figure_long_facts.md` say so, scoped to charts. The image-page prompt is unchanged.
- A picture of a table is delivered as the table step's own grid, written to the student file. The
  model gives it in a compact form (`header_rows` and `rows`, rows of cell strings: a merged
  cell's text in its first cell and `""` in the cells it covers, maths as `\(...\)` converted by
  the table step's own cell code), about a tenth of the output tokens of a cell as an object
  (3 to 4 against 31 to 36); a measured 781-cell table took 7,395 output tokens in all, 3,924 of
them thinking: above the 6,144-token answer, below the 18,432-token retry, so a large table
may need the retry. The table is one
  answer, decided by what the figure is and not by which field the model used
  (`figure_step._table_answer`): for a `table_image` and a `text_image` rows in the chart field
  `data_table` (the first row the headings) go the same way as `table`, which wins when both are
  given (a live answer for a 71 by 11 printed table used `data_table`); the rows of any other
  figure, in either field, are its values: with `values_printed` and a number in the body (a
  chart, a diagram) its data table when it fits, else read out row by row into the long
  description, and only when that fails too the decision `picture_writing_lost`; the model's
  `values_printed=false` is respected, so such values stay an optional extra. A `text_image` with
  a table keeps its own transcription as its transcription. Every grid passes the table step's
  structure checks (a header cell at least, `no_headers`).
  Every cell of every such table (the grid, a chart's values grid, row text) goes through one
  rule, `cell_intake.intake`, which gives ready content (words, and formulas that convert, as
  MathML) or "unreadable". A formula marked `\(...\)` converts through the table step's own cell
  code; one the converter calls "not maths" is only its words (`\(50\%\)` is `50%`,
  `\(\text{N/A}\)` `N/A`, `\(3{,}000\)` `3,000`, `\(1.5\,\text{kg}\)` `1.5 kg`), and one whose words
  keep a backslash or a brace is unreadable. Notation the model did not mark is written as given:
  a `$...$` pair is maths when its content has a maths signal (`\`, `^`, `_`, `{` or a letter) and
  does not end in a separator (`$5-$10` and `$3.50/$4.00` are prices, words); in the words `\%`,
  `\&`, `\#`, `\$` and `\_` are the character, and `\,` is nothing between two digits (`5\,000` is
  `5000`) and a space elsewhere; a token with no backslash is words exactly as written (`n^2`,
  `H_2O`, `Ca(OH)_2`, `max_len`, `__init__`, `^C`, `____`, `http://a.b/c_d`), because the characters
  cannot tell a formula from a name of code and every guess wrote one column two ways; a token with
  a backslash is maths when the whole token converts (`\alpha`, `T:\Omega\to\Omega`), else words
  when it is a path (`C:\temp`), else unreadable. A `~` in the
  words next to a formula is `\sim`. Unreadable is what is left (a backslash that is no command,
  `\n`, `A \ B`; a formula that does not convert). A grid with an unreadable cell is
  read out as row text; row text with one is the required decision `picture_writing_lost`. No path
  writes raw LaTeX, a backslash, or `^` read as a logical "and". Because the row text and every
  ordinary transcription are converted by the equation converter, `_details` also counts the
  formulas of the final long description that do not convert (`figure_details.unconverted_maths`):
  any is the decision `picture_writing_lost`. Merged cells are rebuilt as spans where that cannot
  be read two ways: a `""` after a
  filled header cell with filled cells under its columns in the next header row is part of its
  `col_span`, and a `""` under a filled label in the first column of a row with other cells is
  part of its `row_span` only when that column is a column of row-header labels (different words,
  no numbers: the header policy's test); a blank in a column of numbers stays an empty cell. The
  checks judge the rebuilt grid. A `table_image` with no table in either field is the decision
  `picture_writing_lost`: a long description is never taken for its rows (the guess
  `reads_as_rows` is removed). The caption of a reviewed table picture no longer calls its values
  approximate, and the `values_from_image` note says a data table was read from the picture, not a
  chart.
- A long answer cut off at its limit is asked again once with three times the limit before the
  short prompt, and the short prompt follows when that gives nothing for any reason. A call that
  asks for more output than its step's row was sized for holds the row plus the extra output it
  asks for at the model's output price (`pricing.reservation_usd`: at most its worst case; a
  16,384-token table on opus holds $0.28 instead of $0.53, the 18,432-token retry $0.38 instead
  of $0.60), so the hold covers the extra output; a call that costs more than its hold is settled
  at what it cost and logged (`model_call_over_reservation`; the hold is priced at the list rate, so a
  call that ran long can still pass it). A hold the job's cap or the day's
  cap refuses while the job's other calls are in flight waits for one of them to settle, and
  again for the next, for at most three rounds of `SETTLE_WAIT_S` (`JobBudget.reserve`), and the
  job's other reservations queue behind it in order meanwhile, so the small holds that keep coming
  do not take the room it waits for (the page reader's `ReadBudget` joins the same line, and the
  eval CLI's batch client, which keeps holds while it asks for more, asks without waiting); a hold
  that does not fit even with nothing else out is refused at once. The retry falls back to the
  short prompt only when the budget still refuses it after that. `largest_reservation_usd` and
  `affordable_concurrency` still size by the
  ordinary reservation of each step (a one-page Claude job with long descriptions on keeps seven
  at once at $1.00, as before), and the launch check warns of nothing new. Every measured row of
  `pricing.RESERVATIONS` now has its sized output limit (`RESERVATION_OUTPUT_TOKENS`: equation
  1,024, figure and image page 6,144, table 8,192): a table of more than about 150 cells asks for
  more than 8,192 and holds its row plus the extra output, so it does not stop a small job.
- One outcome for the copy of a picture of writing or a table (`figure_step.Outcome`): `grid`
  (a table written to the student file), `read_out` (rows as text in the long description),
  `lost` (none) or `none` (nothing to copy). One predicate, `figure_details.copy_kept`, says
  whether the copy is kept (a data table shown, or a transcription with its paragraphs); the
  low-confidence rule and the page reader's ask for lost writing both use it. A copy that was
  kept but cannot be relied on is the decision `figure.transcription`: a formula that does not
  convert, or the model's `[unclear]` mark in a cell or in the text (the prompt defines it for a
  word it could not read). Every picture's table that was given and is not shown, for any reason (a layer
  that does not hold its numbers, an `[unclear]` cell, neither a grid nor read out), is lost the one
  way (`figure_step._lost_answer`): no data table, and the model's rows, as it gave them, follow the
  description in the long description, for the reviewer to correct. Raw text reaches no student
  because, while `picture_writing_lost` is open for any cause (no copy, the raw rows, a formula
  that does not convert, `[unclear]`), the fix is not acceptable as it is (`web.review.can_accept`;
  only a deciding save closes it: "Save and accept" checks the text again, even unchanged, and is
  refused when the form has no long description or `[unclear]` is left in it, while "Save, decide
  later" keeps the check open and the copy out of every draft, Accept and bulk accept) and no draft or
  student file holds the figure's long description (`figure_details.writing_lost_open`, used by
  `assemble`); the card says whether the box holds the model's uncorrected reading or nothing was
  copied, and names the buttons. `[unclear]` is checked
  in every long description that would be written, not only a kept copy, and no figure's grid holds
  it: a chart's printed values with an `[unclear]` cell are lost the same way, estimated ones are
  dropped. A
  picture's own table that was given and is not shown is `lost` whatever else was kept, a
  `text_image` with a transcription included. A long answer that was asked
  and never came back (cut off twice, refused, no budget for the roomy ask) is lost whatever the
  short prompt then calls the figure, and the decision is raised once.
- A picture of writing or a table left without its copy is a required decision on the figure
  step. On the page reader's route it is one only when the figure has no long text, no shown
  table and no page element of the reader's that carries words inside its box (30 words or more,
  counting only elements whose box was placed, not the page box an unplaced one carries; a
  table the reader placed there counts the words of its cells);
  otherwise it keeps the optional notice. The message names the buttons "Save and accept" and "Save, decide later". A reader figure's "printed" values with no usable box and a text layer present count as estimated.
- Page reader: a close-up answer keeps the draft figure's data table; a data table's
  `data-basis` is honoured. The reader prompts are unchanged (they are gated on a measurement).
- Recorded answers: the long figure prompts changed with the compact table format
  (`figure_long-66793007`, `figure_long_facts-fdd5c122`); the 28 answers the replay check
  (`tests/workflows/test_replay_complete.py`) asks for were recorded again at `6bf9e2b7`, so it
  finds none missing. The prompts are unchanged by the later fixes.

### A recording's dollar limit holds calls that are still out

Nothing in the pipeline changes. A live refresh of recorded answers (`corpus_refresh.py --live`,
and every eval that passes a live limit to `eval/answers.CachedClient`) now holds each call's
estimate (the reservation the job budget makes) against the run's limit before the call is sent,
next to what earlier calls paid and what the calls still out hold. Before, the limit was checked
only against settled spend, so calls running side by side all started under it: the refresh of
2026-12-12 paid $1.18 under a $1.00 limit; a second refresh under the fix paid $0.72 of $0.80.
The refresh's report also printed only the answers it asked for, which read as if they were all
recorded (106 asked, 37 recorded); it now prints what a live run recorded and what each file
still lacks after it. The corpus holds the 65 answers the two refreshes recorded, for the
typed-maths uploads and the other committable files that lacked them.

The chatbot recordings (`proof.chatbot`, `proof.chatbot_batch`) ask the free token count again
after a dropped connection or a server error (`with_retries`); one TLS error in the count used
to end the whole run.

## Pipeline 0.5.33, render 13 (2026-12-12): the labels the build loses are no longer declared by the page checks

`PIPELINE_VERSION` is 0.5.33 and `RENDER_VERSION` stays 13. Nothing new is stored: roll back to
0.5.32 freely. This follows an independent review of 0.5.32's printed labels (its six Low findings).

- A figure keeps one data table, the last with rows, and none when it is a decoration (its data
  table is never shown): the labels in the tables it drops are counted lost, not shown. "Data
  table" joins the parts a figure drops (a table with no rows, a decoration's summary, long
  description and facts, a description with too many formulas); the other parts were already
  counted.
- Which printed labels the student sees is the build's to say, and the page checks
  (`page_align`) no longer keep their own copy of its rules: they declare every `data-label`
  outside a transcriber's note (whose label stays with the note), in every part of the answer,
  also the parts whose words are not the page's (a checkbox, a blank, handwriting, an image, a
  figure's summary, long description and facts, a decoration's parts), except the labels the
  build lost (`Reading.unread`, filled by the reader pass from the build's own count). Each is
  aligned where the build reads it; a part with no label to declare leaves the blocks as they
  were, and every block of a numbered item keeps the item's number drawn by the list. A
  decoration's table that the page prints is lifted out of it, as out of any figure, and a
  handwritten or image figure is read as a figure (its medium is the picture's: its caption is
  read, but not its facts or the table it holds, which have no glyphs to hold to). A lost label's
  line is flagged as words left out, as before 0.5.32, through the existing `omitted` flag and
  its reviewer note, with no new notice code.
- A page whose build lost a printed label (`labels_lost`) gets the "words left out" page note
  even where no line can be flagged (a scan with no text layer, checks that failed, a
  handwritten label, a label the list draws as its marker), counted as `omitted_note_placed`;
  before, the loss showed only in the record.
- A decoration keeps no data table, so its data table's label no longer starts its caption: it
  is counted lost with the table.
- The build finds the flow holders that still wait for a label by their `id`, so a long run of
  bare labels followed by holders takes linear time (8,000 of each: 4.4 s before, 0.3 s now); the
  parser counts the empty spans it keeps for a label toward its 20,000-node limit.
- The wording of the 0.5.32 entry and of the production profile now says "the 31 pages (27
  scanned, 2 mixed, 2 others)", and `docs/page-reader.md` says which measure "improved 8 and
  regressed 4" is on (pages whose count of high-severity errors went down or up).
- Made again at 0.5.33: `latest-headings.json` and `latest-tables-local.json` (no score changes,
  only the version and the timing percentiles: neither task reads a page-reader answer).

## Pipeline 0.5.32, render 13 (2026-12-12): printed labels kept on any element; the reader takes scans from 2026-12-13

`PIPELINE_VERSION` is 0.5.32 and `RENDER_VERSION` stays 13. Nothing new is stored: roll back to
0.5.31 freely.

### Printed labels

- On a scanned test page the page reader wrote each answer option's printed number as
  `data-label` on the table cell that held it. The vocabulary allowed `data-label` only on
  blocks, so all six numbers were dropped without a word to the student. `data-label` is now
  allowed on any element.
- The parser leaves the label on its element, and each reader of `page_reader_build._Walker`
  reads the label of the node it reads, where the page prints it: a list item's is its marker, a
  paragraph's its start or its display equation's number, a table's and a figure's (and a data
  table's) the start of the caption, a row's (and its row group's) its first cell, a list's or a
  flow holder's (`div`, `aside`, ...) its first words, an inline element's before its words, a
  `sup` or `sub`'s after its script, a label standing between rows, cells or items the next
  one's. An earlier version moved labels into words in the parser, with its own copy of how the
  build reads each element; that copy drifted and is gone.
- The reader record counts `labels_as_text` and `labels_lost`: a label no reader read, one in a
  part the build drops (a table with no rows, a decoration's summary, long description and facts,
  a description with too many formulas) and one of the reader's figure that the close-up's figure
  does not carry is lost. A note's label stays counted: the note is kept.
- The page checks (`page_align`) align every label as declared words where the build reads it,
  so a figure's printed label is no longer flagged as words left out; a table in a
  `table-image` figure is aligned, as the build lifts it.
- A table reads only its last caption (its figure's figcaption only when it has none of its
  own) and a figure its last caption and summary; a doubt mark in a caption or summary the build
  does not show is no longer raised (its words are not on the page). An answer with no label can
  still read differently from 0.5.31's: an earlier caption's orphan inline equation, which the
  build does not show, is no longer kept, so the element ids after it can be numbered anew.
- The record names each dropped attribute, class and report key (`dropped_attr_x` ...) only
  when it is a vocabulary word; the model's own names count as "other".

### The page reader on scanned pages

- `FEATURE_PAGE_READER` is on in production since 2026-12-12 00:22 UTC (typed pages with maths);
  the production profile now says so.
- The privacy row `page_reader_scans` is stated from 2026-12-12 and starts 2026-12-13:
  `PAGE_READER_SCANS` goes on in production that day (a start before it is refused). On the 31
  pages of 11 real course PDFs the switch moves (27 scanned, 2 mixed, 2 others), blind graders found a
  high-severity error on 19 pages with it against 21 without, and preferred it on 20 of the 29
  pages they did not tie; on 20 hard pages it lost lines with no mark on 3 against 6. Scanned
  pages are still not as good as typed ones (docs/page-reader.md).

## Pipeline 0.5.31, render 13 (2026-12-11): OP-46 step 2, three fixes for what the page reader leaves out

`PIPELINE_VERSION` is 0.5.31 and `RENDER_VERSION` is 13 (a stored page is made again). The result
gains optional fields only, and one note kind, "layer", which 0.5.30 does not know: roll back to
0.5.30 only before the first reader page with a layer note (docs/deploy.md); after that, fix
forward.

### Fix 1: pictures of writing are transcribed on the figure

- All six figure prompts (`figure.md`, `figure_facts.md`, `figure_exam.md`, `figure_exam_facts.md`,
  `figure_long.md`, `figure_long_facts.md`) can answer the type `text_image`: a photographed or
  scanned page of writing, a picture of typed text or code. It is a type of the step's answer only:
  the fix is stored as role `text-image` (`figure_type` `other`), which is now one of
  `INFORMATIVE_ROLES`, so it is never decorative. With long descriptions on, the long
  description of a `text_image` or `table_image` is the transcription (every word in reading order,
  one line each, maths in `\( \)`, `[unclear]` with `long_description_unsure`). An empty one, or
  one over `figure_details.TRANSCRIPTION_MAX_CHARS` (20,000, above what the output limit can hold:
  only a runaway), is not kept, and the figure has the notice below. A `table_image` is transcribed the same way, row by row with each
  cell led by its column heading (its printed grid is not made a `data_table`: `data_grid` needs
  numeric cells and `printed` is checked against PDF text a raster table lacks). Prompt versions
  change with the text, so every recorded and cached figure answer is asked again; the eval guard
  asks for new `latest-figures.json` and `latest-document.json` reports.
- The fix records that its long description is the picture's text: `FigureFix.transcribed`
  (optional, left out of the stored result when false, so 0.5.30 reads the file). The step sets it
  for a `text_image` or `table_image` answer whose transcription was kept (long or exam prompt); a
  reviewer who writes or changes the long text of a figure of role `text-image` or `table-image` sets
  it, and saving only the alt text does not. The details after such a figure say "Text of Figure
  N", not "Description of Figure N".
- New notice `picture_writing_not_transcribed` (optional, never a decision, PDFs only): a figure
  of role `text-image` or `table-image`, from the figure step or the page reader, that is not
  `transcribed` and has no shown data table (long descriptions off, a capped, cut-off or failed
  transcription, or a long text the page reader wrote, which is a description). The review screen
  offers the long-description box for it. Rows added to `core.page_checks`, `NOTICE_CODES`,
  `web.messages.NOTICE_MESSAGES` and `web.notice_places`.
- Program code in a transcription keeps its lines and their indentation: the long prompts ask for
  it between two lines of three backticks, `figure_details.clean_long_description` keeps those lines
  as written (invisible characters removed, tabs as four spaces) and the student file writes them as
  `<pre><code>` (a block with a line over `CODE_WIDE_CHARS` is a tab stop, as every code block).
  Only a line that is a fence alone (or with a language's name) opens a block; a line with its
  code between fences on it is a block of that one line, so a snippet written inline is neither
  lost nor turns the words after it into code. A `\(` inside code is not counted as maths, so a
  reviewer can save a transcription of regex or LaTeX source.
- Exam mode transcribes printed words: `figure_exam.md` and `figure_exam_facts.md` ask for the long
  description of a `text_image` or `table_image` only, verbatim and never solved, explained,
  finished or corrected (schema `FigureTextOutput`); any other long description in an exam answer is
  dropped. Before, an exam gave no transcription at all.
- `LONG_MAX_OUTPUT_TOKENS` is 6,144 (was 4,096): a dense typed page, about 6,000 characters of
  LaTeX inside JSON, is about 4,700 tokens; the longest of 84 measured transcriptions was 2,853
  characters. The figure reservations are raised with it (`models.pricing.RESERVATIONS`: opus
  0.065 to 0.13, haiku 0.0015 to 0.003 dollars). A long answer cut off at its limit is asked again
  once with the short prompt, so the figure keeps its alt text and gets the notice
  (`figure_step._cut_off`); both calls are billed and recorded. An exam answer cut off the same way
  is asked again with the exam prompt for the short fields only (`figure_step._alt_only`), so it
  too keeps its alt text. Such a cut-off answer is not also sent to the other model
  (`call_with_fallback(asks_again_if_cut_off=True)`); every other step keeps the fallback for a
  cut-off answer, where the other model, at its own effort, may think less and finish.
- The exam schema's `long_description` asks for nothing but the words of a picture of writing
  (before, it also asked for a description of other complex figures, which the exam drops).
- Review: an emptied box is sent as empty, so emptying a figure's longer description removes it, as
  the screen says. FastAPI gives a field sent empty its default (None), which the review route
  read as "not sent" and answered "Nothing changed" (`deps.form_fields`).
- What a transcription holds (the four long and exam prompts, all with the same rules): every mark
  on a symbol as printed (a prime, a bar, a hat); in brackets, what a colour, box, shading, circle
  or line through marks, the part given by its printed symbols and never by a name for it; and a
  drawing inside the picture as a "[Drawn: …]" note. A structure drawn with its atoms is a condensed
  formula of what is drawn; a part drawn as lines without atoms (a ring as a shape, a zig-zag
  chain) is described as drawn (corners, lines, the circle or double bonds inside, wedge and dashed
  bonds, where each printed group joins), never as atoms it does not print; every arrow is given
  with where it starts and points, never with a meaning unless printed; any other sketch is
  described enough to rebuild it. Nothing is named unless the name is printed. In an exam a graph
  inside the picture is given as an exam alt text gives a chart (axes, range, labels, what is
  drawn), never its trend, extremes or a value read off it. A table with no printed headings is
  read with its cells separated, no heading made up. These rules come from four blind-checked
  re-tests of hard pages (an exam page of drawn structures, a handwritten course page): names
  given to drawn structures (a hint in an exam), dropped primes, structures as loose labels, an
  added ring formula, unmarked highlights.
- For a picture of writing, the answer's `confidence` covers the copy as well as the alt text, so
  a transcription the model is unsure of is a decision for a reviewer like any uncertain figure
  (before, the alt text alone set it, and a one-line alt text is easy to get right). The prompt
  and the answer format both say so (`FigureTextOutput` has its own `confidence` text; the short
  figure answer's is unchanged). The prompt asks for 0.5 or more whenever the model can say
  what kind of writing or table it is, copying what it can with `[unclear]` for the rest. The
  step does not rely on that number: a figure whose copy was kept and whose alt text is not empty
  is never abstained; under `abstain_confidence` it is NEEDS_REVIEW `low_confidence` with its
  proposal (`figure_step._fix`). Only a picture with no copy kept is abstained on its confidence.
  The exam retry for a cut-off answer (no copy asked) tells the model its confidence covers the
  alt text only.
- The schema's `long_description` text agrees with the transcription rule.
- Measured on the recorded corpus answers ($0): of 21 `text_image` answers, 14 copies the model
  marked unsure all sit below the accept bar (lowest 0.4, none abstained) and go to a reviewer as
  `long_description_unsure`; the 7 sure copies are accepted. The decisions record
  (`data/eval/burden-corpus.json`, 47 uploads, 114 pages) has 65 required decisions where 0.5.30
  had 69: figure decisions 24 to 20 (`long_description_unsure` 4 to 10, `below_accept` 8 to 0,
  `low_confidence` 2 to 0, `empty` 2 to 0, `decoration_unproven` 6 to 4, `too_long` 1 to 2,
  `values_from_image` 0 to 1). Every upload is replayed: the 26 kept-out uploads owe 3,140
  answers (2,885 at 0.5.30), because every figure prompt changed and a kept-out file is never
  sent to a model. The figure report: judge pass 13 of 13 (exact 95% interval 0.772-1.000), mean
  score 4.77; it runs the short prompt `figure.md` with long descriptions off on 13 charts,
  diagrams, illustrations and photos, so it does not measure the transcription or the confidence
  change. The document report: equation accuracy unchanged on 30 matched equations except one
  secondary-symbol reading (29 to 28 of 30, in both secondary scores, a re-read that varies run
  to run; the equation prompts are unchanged), mean TEDS 0.867 to 0.870, one optional note more.
- The figure eval reports the by-type counts with `text_image` as its own type
  (`eval.pipeline_eval._reported_type`); the review screen's alt guidance has a `text_image` entry.
- Privacy: no new recipient. The crop of a picture of writing already went to the figure model; the
  answer is longer.

### Fix 2: the page's own text checks what the reader wrote, at no cost

- `pipeline/page_reader_layer_check.py` compares the words of a reader page with the PDF's text
  layer, after the reader pass and before the steps, on pages whose layer is visible and decodes
  cleanly. A word the reader dropped between two words that both sides share is put back from the
  layer's own characters; any other stretch missing is counted (`layer_unrestored`), not noted
  (docs/page-reader.md). It runs on the pages of the image-page pass too, where it can only count.
- A restore makes a note (kind "layer"), which is the reviewer's: the review screen shows it under
  "Checked against the page's own text", the student file does not (`inline_text.STUDENT_NOTE_KINDS`
  is `look` only), and the job page counts the pages that have one in the new notice
  `layer_words_noted` (optional). Unrestored stretches were notes too until a blind check of them
  on 8 census pages: 1 of 12 was a real loss, the rest words the reader wrote in another block,
  running heads outside the margin band and pieces of equations; the 3 restores all matched the
  printed page. A note prints a power or subscript as `x^2`, never as
  LaTeX. A restore takes no slice with a maths letter or digit, and checks that the word at its
  offset is the word it aligned (offsets of the words between two inline equations count from the
  start of the text).
- What is compared leaves out page furniture the way layout does (`PageLedger.lost["furniture"]`
  glyph ids, then a line of page digits within `PAGE_NUMBER_BAND` of the page's edge). A stretch is
  excused as moved only by `MOVED_MIN` or more letters and a run of the same words: a line of the
  page's output, the same words elsewhere in the document, or a block of the page's output that has
  no partner in the layer. Before, any run of letters found anywhere excused a stretch, which hid
  short lines by chance and let a dropped word through whenever it was written elsewhere. On the
  replay of 27 recorded pages (docs/page-reader.md): 16 flags and 3 restores before, 21 flags and 3
  restores after. Two pages lose their running head's flag; short lines and tick labels of plots
  that layout does not box as figures, which the old rule excused by chance, are now flagged.

### Fix 3: a nested list's label is kept

- A list item that holds nothing but a nested list ("1." over "(i)", "(ii)") gives its label to the
  first nested item ("1. (i)"), in the page reader's pages and the image-page pass alike; the
  student file writes the nested items as one list with their printed markers (before, the
  outer label was lost and the reader's items were two lists of one item each).
- An item's list is decided by its own marker, the last word: "1. (i)" goes with "(ii)", "Q1 (a)"
  with "(b)", and "2. •" with the bullets after it. A list with an outer label is printed with its
  markers, never numbered or bulleted by the browser ("1. a." then "b."; "2. •" then "•").

### The page reader reads typed maths pages only, unless `PAGE_READER_SCANS` is on

- New setting `PAGE_READER_SCANS` (off by default). With the page reader on and this off, the
  reader reads only pages routed as typed maths (R2, or a page with another route that also
  has an R2 reason); every other page, scanned, handwritten or picture, goes through the
  image-page pass exactly as with the reader off. One rule decides it (`reader_route.Takes`)
  for layout, the image-page pass and the reader. Reason: on a blind-graded run over real course
  PDFs the reader was much better on typed pages, but on scanned pages it dropped lines
  without saying so (OP-46), and nothing checks coverage on a page with no text layer. Output
  with the reader off does not change.

## Pipeline 0.5.30, render 12 (2026-12-10)

- `PIPELINE_VERSION` is 0.5.30 and `RENDER_VERSION` stays 12. In this release: running heads and
  page numbers are found by repeating and standing apart; a table cell with a relation sign is
  maths; the page reader's v8 prompts are its measured pair (the reader stays **off** in
  production until its privacy row starts); with the reader on, a scan's display is the
  reader's reading and the crop's reading checks it.
- Running heads and page numbers (OP-26): a line is a running head or foot when it repeats and
  stands apart from the body (smaller, italic or another family); the band of the page only
  bounds the search (14 % of the height, 10 % before), and a page number counts up across pages,
  alone at an edge or at the start or end of a head. A blank to fill in and the label of a
  column are never taken. This changes output with the page reader **off**: 2 of the 73 corpus
  uploads (both running heads and page numbers), 18 of 398 course-census files (211 elements
  removed: 98 page numbers, 69 repeated heads and feet, 16 joins across pages, 28 other heads
  and re-cut slide elements). On layout-dev-1, 210 of 267 pages read right before and after; two
  paragraphs are now joined across a page. A superscript digit is no longer read as a number
  where one is parsed (`isdecimal()`).
- A table cell whose LaTeX has a relation or an operator sign but no command (`< 0.17`, `a = b`,
  `a + b`) is written as maths, and the words between formulas in a cell are no longer dropped.
  This changes output with the page reader **off**, on the typed-PDF path and the image-page path:
  on the recorded table answers of the development material that may be read here (145 unique
  tables, 1,013 cells with LaTeX), 63 cells in 18 tables go from plain text to maths (57 hold a
  relation sign, 6 a sum or product); no cell with a trailing `*` or `+` after a number or a
  letter (`0.03*`, `A+`, `10+`) is maths: those are footnote or grade marks and stay text, and a
  number's own plus stays text as a minus does (`+0.3`, a lone `+`, `1.2e+03`). A cell whose text
  is the words of its LaTeX without the formula between them takes the LaTeX's printed text; a
  number missing a character (`12` for `1.2`) keeps the model's text, as before. Neither of
  these last two changes a cell of those 145 tables.
- Eval at 0.5.30: every headings and tables-local score is the same as at 0.5.29. The decisions
  record, made again with every upload replayed (the kept-out ones too, with no key), asks the
  same 69 decisions on the same 114 pages of the 47 measured uploads; of the 26 kept-out uploads
  that owe answers, `w_pset_801` owes 136 where it owed 130: the running heads it no longer keeps
  change the text sent with two of its figures (six figure requests the recording does not hold).
- With the reader on (still off in production): a display equation of a page with no text layer
  is the reader's reading, and the equation step's crop reading is the check. Where they differ the
  card is a required decision showing both (`reader_crop_mismatch`; `page_reading_mismatch` is the
  one-reading case again), and the choice is recorded by source (`replaced_crop`,
  `replaced_reader`). A table cell's
  `rowspan` and `colspan` reach the grid, cut to the room the table has (where no row is all
  single cells, two rows whose stated spans agree give the width). A page the page checks
  found words left out of always gets its one note (on a paragraph, else a table or figure, else a
  heading or display once its card exists, where it is listed even when that card is clean) and
  the page's record counts it. A table caption keeps its maths as MathML, unless its words print
  `~ { } ^ \`, which then keep the spoken caption.
- "Read again" on any display of an image page whose served reading is the whole page's (the
  reader's proposal, a typed page's reading, or the image-page pass's reading the crop agreed
  with) keeps that reading as the other one to choose, and so does every later "Read again";
  before, it was lost unless Undo brought it back. This reaches the image-page path with the
  reader off too.
- `eval burden --out` does not write over a record when this replay could not run uploads the
  record measured or owes answers for (their files not fetched here); it names them.
- The one-reading `page_reading_mismatch` message no longer says a second look at the crop
  agreed with neither: no second look is made.
- Privacy: the page reader's row (what it sends, and to whom) is stated, and `ops/launch.py`
  refuses `FEATURE_PAGE_READER` before the row's start day.
- Roll back: 0.5.29 refuses a result holding `EquationFix.other_source` "page_reader", which
  "Read again" above stores. Roll back to 0.5.29 only before the first such "Read again" or the
  first page the reader reads; after that, fix forward (`pipeline/run.py`, docs/deploy.md).

Older releases: [docs/history.md](docs/history.md)
