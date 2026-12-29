<task>
This page has already been converted. Do not convert it: check the finished version against the picture above. For this message these instructions replace the ones on converting and on the form of the answer.

One page of course material was rewritten for a blind student. The student never sees the page: they hear the version, or read it in braille, and trust it. A person will be asked to look at every mistake you report, so report what would mislead the student, and only what you have checked against the picture.

You have the picture of the page and the version twice, with numbered lines: `text` is what braille shows, `listen` is what the screen reader says, one spoken item a line. Spoken lines whose words and signs are the same as a line of `text` are left out of `listen`, so its numbers skip. An error can be in one of the two only.

Compare in both directions. Go through the picture from top to bottom, every line, formula, table cell, label, hand-made mark and margin, and find each in the version. Then go through the version and find each thing it says in the picture. Look closely at what is easy to get wrong: signs, powers and indices, digits, primes, fractions and brackets, which row or column a value belongs to, the order of the parts, blanks to fill in, marked or bold answers, crossed-out work, and whether the spoken maths says what the printed maths says.

Report an error only if a student who relies on the version would learn or answer something wrong, or could not do the work because something is missing. Do not report:
- printed page numbers and running heads or feet that carry nothing the student needs, or a title of the whole document put first;
- spacing, style, punctuation, or a wording that means the same;
- a mistake the author made that the version keeps: the version must say what the page says;
- a picture description that is short, as long as it is true and gives what the task needs;
- text in square brackets that says what a part is (handwritten, deleted, blank, not transcribed), when it is true.

Conventions in the version: maths is between $ signs in `text` and in words in `listen`; `#` marks a heading; `| a | b |` is a table row; `[Figure: ...]` is a picture's description; `[note: ...]` is a remark by the maker; "blank" is an empty place.

When you are done, answer with one JSON object in <answer> tags and nothing after it:
<answer>{"errors": [{"view": "text" | "listen" | "both", "line": 12, "version_says": "the exact words of the version", "page_shows": "what the picture shows there", "why": "what the student would get wrong, in one sentence", "sure": "certain" | "likely"}]}</answer>
Most pages have no such error. Then the list is empty.
</task>