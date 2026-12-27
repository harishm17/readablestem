---
name: ReadableSTEM
description: Accessible web pages from STEM course PDFs. The interface follows one thing at a time, from the PDF to what students get.
colors:
  background: "#ffffff"
  surface: "#f5f7f7"
  surface-2: "#ebefee"
  ink: "#192525"
  ink-muted: "#444f4e"
  accent: "#104e49"
  accent-hover: "#073733"
  accent-tint: "#e6f0ee"
  visited: "#553168"
  border-control: "#687e7b"
  border-subtle: "#ced6d4"
  focus-outline: "#0b3d91"
  focus-halo: "#ffd33d"
  ok: "#155a36"
  warn: "#7a4100"
  err: "#9b1c1c"
  dark-background: "#131717"
  dark-surface: "#1a2020"
  dark-ink: "#f0f3f1"
  dark-ink-muted: "#c1cbca"
  dark-accent: "#a0dfd1"
typography:
  display:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: "clamp(2.625rem, 1.5rem + 4.2vw, 4.5rem)"
    fontWeight: 600
    lineHeight: 1.05
  headline:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: "clamp(1.625rem, 1.45rem + 0.8vw, 2rem)"
    fontWeight: 600
    lineHeight: 1.2
  title:
    fontFamily: "Source Sans 3, system-ui, sans-serif"
    fontSize: "1.4375rem"
    fontWeight: 700
    lineHeight: 1.2
  body:
    fontFamily: "Source Sans 3, system-ui, sans-serif"
    fontSize: "1.0625rem"
    fontWeight: 400
    lineHeight: 1.6
  code:
    fontFamily: "Source Code Pro, ui-monospace, monospace"
    fontSize: "0.9em"
    fontWeight: 400
    lineHeight: 1.4
  math:
    fontFamily: "Latin Modern Math, STIX Two Math, Cambria Math, math"
    fontSize: "1.6rem"
    fontWeight: 400
    lineHeight: 1.3
rounded:
  control: "5px"
  frame: "8px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "16px"
  lg: "24px"
  xl: "32px"
  xxl: "48px"
components:
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.background}"
    rounded: "{rounded.control}"
    height: "44px"
  button-secondary:
    backgroundColor: "{colors.background}"
    textColor: "{colors.accent}"
    rounded: "{rounded.control}"
    height: "44px"
---

# Design System: ReadableSTEM

## The idea

Follow one equation. Every screen shows the thing itself (an equation, a page, a table, a figure), then what
became of it, then the one thing to do. Rules and white space group things; boxes, tints and icons do not.
It should feel like a well-set textbook with a calm tool beside it.

There are two modes. **Read** pages (`body.mode-read`: landing, demo, guides, help, offices, limits, pricing,
security, privacy, terms) are for reading in order. **Operate** screens (upload, My documents, the document
page, review, accept-many, Symbols, courses, account) are for doing one thing and leaving. They share the
header, the type, the color and every component. The converted student page is a separate product with its own
sheet and is not styled from here.

## Color

White ground, near-black green ink, one accent: a deep teal. The accent marks what can be pressed and the
2px rule over evidence; nothing else. All text is at least 7:1 on its ground in light and dark.
`border-control` is for the edge of a control (3:1 or more); `border-subtle` is for rules between rows.
Status colors always come with a word, and `warn` means only "this needs you". Yellow is for focus alone.

Dark mode follows the visitor's setting, with its own token values and no switch. A picture of a document stays
white paper in dark mode (`--paper`, `--paper-*`), and so does what is drawn on it (`--pmark-*`).

Not used: tinted paper grounds, a second accent, red or orange as decoration, gradients, glass, shadows, pills,
small capitals above headings, grids of icon cards.

## Type

Source Serif 4 600 for every h1 and h2 and for the question on the review screen. Source Sans 3 400 and 700 for
the rest. Source Code Pro for LaTeX. Latin Modern Math for equations. All self-hosted.

Seven steps, `--step--1` to `--step-5`: 15, 17, 18, 23, 26 to 32, 34 to 48, 42 to 72 pixels. 15 is the floor.
Only the landing headline takes the largest. The sizes of text and headings are set once at the top of
`app.css`; a heading that must be an h2 for the outline but should look smaller takes `.card-title`.
Heading levels never skip.

## Layout

4px grid (`--space-1` to `--space-9`). The page is 75rem wide, the review screen up to 90rem. The header and the
footer always use the full page width, so they do not move from page to page.

- A Read page with several parts has its text on the left and "On this page" as a rail that stays in view on the
  right from 66rem. Below that width the list stands above the text.
- A Read page without parts is one column of 50rem in the middle of the page.
- An Operate screen puts what you decide or change on the left and what it is about beside it. The review screen
  is the other way round: the page of the PDF on the left, the decision on the right, as people hold the two.
- Settings and facts are `.rows`: the name of the part in a 14rem column, its content beside it, a 2px rule at the
  top and 1px rules between. They stack below 58rem.
- Prose is at most 68 characters wide. Nothing scrolls sideways at 320 pixels or at 200% zoom, except a picture
  or a table inside its own box, which can take focus and says so.

Buttons are at least 44px high, every other target at least 24px, and 44px for a finger.

## Components

- **Rule and row.** The 2px rule opens a block of evidence or facts. 1px rules separate rows. This replaces the
  card nearly everywhere. A frame (1px, 8px radius) is only for a picture of a page or the file field.
- **Buttons** (`controls.css`, the only file that colors one). One filled button on a screen, for what most people
  come to do. The others are outlined. Bold underlined links with an arrow are for going on to another page.
  A button says what happens and to what; a spoken suffix names the item ("Looks right (equation 1)").
- **Status.** An icon and a word in ink. Only "needs you" and errors have a color.
- **Folds.** `details` with a triangle, one rule above. Nothing a person must know is inside a closed fold, and a
  link to something in a fold opens it.
- **Fields** (`components/fields.html`) and **notices** (`components/notices.html`) are written in one place each.
  An error has a thicker edge and a sign, never color alone, and starts with a hidden "Error:". The error summary
  takes the focus when the page loads.
- **People** (`components/people.html`): one row a person, with what they may do and the buttons that change it.
- **Focus ring:** a 3px dark outline with a 5px yellow halo; in dark mode a yellow outline; the system color in forced
  colors. Do not change it.

Every component is on `/style` (development only) in light, dark and forced colors.

## The review screen

One decision at a time. In this order: where you are ("Decision 2 of 5"), the question in plain words, one or two
sentences on why it is asked, the picture from the PDF, what the student page has, then the answer.

- The answer comes after the evidence and stays in the flow. It never floats over what it is about.
- The question can be answered by its buttons. "Does equation 1 match the PDF?" is answered with "Looks right" or
  "Edit the LaTeX". Two readings are answered with "Keep version A" or "Use version B".
- Where nothing could be read, the question is "What should students get for …?" and the choices stand in one list.
- A field that was changed turns "Looks right" into "Save changes", so one button is always the right one.
- After a decision the next one opens, with what was saved and Undo above it. Undo also gives back the typed words.
- On a phone the picture, the reading and the buttons follow each other, and the page of the PDF is one press away.
- Accept many, Symbols and the list view are for people who want them, behind links in the header.
- Keyboard shortcuts are optional, listed on the screen, and never answer for a whole page.

## Words

- Say what happened, then what to do. "The tool could not rebuild this table, so the student page has a picture of it."
- Say "you", "the tool", "your PDF", "the student page". A picture is a "picture", not an "image".
- The same act has the same verb everywhere: convert, review, keep, delete, download.
- Give the consequence before the button that causes it.
- Say each thing once. Limits are on `/limits` and `/pricing`, who holds what is on `/privacy`; other pages link there.
- "Checked" is only for what a person decided. Never claim compliance, or that the tool beats another. A number
  comes with its sample size and its month.

## Stylesheets

Plain CSS in `src/readablestem/web/static/`, loaded in this order, without cascade layers:

- `tokens.css`: fonts, color, type, space, radius, widths, layers.
- `controls.css`: buttons and their forced colors. Shared with the listening player.
- `app.css`: the base, then components, then one block per screen. A component keeps its base, responsive and
  forced-color rules together; a new rule goes to its component, not to the end of the file.
- `listen.css`: the listening page. `offices-summary.css`: the one-page summary that is printed.

No bare `z-index` or color number outside `tokens.css`, apart from the marks on the page picture, whose white halos
and sizes are literal.
Motion is none, but for 120ms color changes where the visitor has not asked for less.
