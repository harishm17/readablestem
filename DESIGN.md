---
name: ReadableSTEM
description: Accessible web pages from STEM course PDFs; a plain, technical, reader-first interface that shows the real output.
colors:
  ink: "#16181d"
  ink-muted: "#474c55"
  surface: "#f5f6f8"
  surface-2: "#eef1f5"
  background: "#ffffff"
  accent: "#1c46ad"
  accent-hover: "#16388a"
  accent-tint: "#e8eefb"
  border-control: "#767b85"
  border-subtle: "#d5d9e0"
  focus-outline: "#0b3d91"
  focus-halo: "#ffd33d"
  ok: "#155a36"
  warn: "#7a4100"
  err: "#9b1c1c"
  dark-background: "#0f1115"
  dark-surface: "#171a20"
  dark-ink: "#e9ebef"
  dark-ink-muted: "#b4bac4"
  dark-accent: "#8ab4ff"
typography:
  display:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: "clamp(2.25rem, 1.7rem + 2.4vw, 3.5rem)"
    fontWeight: 600
    lineHeight: 1.1
  headline:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: "1.75rem"
    fontWeight: 600
    lineHeight: 1.2
  title:
    fontFamily: "Source Sans 3, system-ui, sans-serif"
    fontSize: "1.375rem"
    fontWeight: 700
    lineHeight: 1.2
  body:
    fontFamily: "Source Sans 3, system-ui, sans-serif"
    fontSize: "1.125rem"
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
  hero-math:
    fontFamily: "LM Math Hero, Latin Modern Math, STIX Two Math, math"
    fontSize: "1.5em"
    fontWeight: 400
    lineHeight: 1.3
  label:
    fontFamily: "Source Sans 3, system-ui, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 700
    lineHeight: 1.4
rounded:
  control: "4px"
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
  card:
    backgroundColor: "{colors.background}"
    rounded: "{rounded.frame}"
    padding: "24px"
---

# Design System: ReadableSTEM

## Overview

A reader-first, technical interface for instructors, accessibility staff and procurement reviewers. It is plain on purpose: one blue accent, humanist text, a serif for headings where people read, generous line length control, and the real converted output shown beside its PDF. References (approved 2026-11-03): Observable Framework docs (prose column, serif display, dark mode from tokens), Stripe Docs (restraint, 4px grid, 4 and 8px radii) and arXiv HTML (the converted page as a paper). GOV.UK is not a visual reference; its focus ring, error summary and forced-colors care are the accessibility floor.

Two modes. Read and Persuade surfaces (landing, compare, help, guides, offices, privacy, terms, limits) use Source Serif 4 600 for h1 and h2 and 18px prose in a 68ch column. Operate surfaces (upload, documents, job page, review split and list, Symbols, account) use Source Sans 3 700 headings, 16px text and scan-first density. The converted student HTML is a separate artefact and is not styled by this system.

## Colors

One accent (`accent`, 8.30:1 on white, 7.68:1 on `surface`). Neutrals are cool slate. Status colors (`ok`, `warn`, `err`) are semantic only, always written out in words, and sit on their tints at 7:1 or more. `warn` means only "needs you" (decisions, a part left); Converting, Waiting, Stopping and Canceled are drawn in ink. All text is at least 7:1 in light and dark. `border-control` (4.25:1) is the border for inputs and checkboxes (3:1 non-text rule); `border-subtle` is decorative only. Dark mode follows `prefers-color-scheme` with its own tokens (accent `#8ab4ff`); there is no toggle. Pictures of documents stay on white "paper" (`--paper`) in dark mode and use the light tokens inside.

Links in text are always underlined. Yellow is reserved for focus.

## Typography

Source Sans 3 (400, 700) for text everywhere; Source Serif 4 600 for display, h1 and h2 on Read/Persuade surfaces; Source Code Pro 400 for LaTeX and code; Latin Modern Math only for equations. Self-hosted woff2, latin plus a greek range loaded on demand, about 59 KB on a typical page. Scale: 56 (fluid 36-56) / 44 (fluid 32-44) / 28 / 22 / 18 / 16 / 14. 14px is the floor. Prose line height 1.6; UI 1.4. No tracking except -0.01em at display size.

Text and headings are set once, in the top of `app.css`, by the kind of screen:

| | Text | h1 | h2 | h3 | h4 | `.hint`, `.small` |
|---|---|---|---|---|---|---|
| Operate screens | 16 | 28 | 22 | 18 | 16 | 14 |
| Read pages (`body.mode-read`) | 18 | 44 (fluid 32-44) | 28 | 22 | 18 | 16 |

The header and footer stay at 16 on every page. No rule sets a heading's size by where it sits. A title that has to be an h2 or h3 for the outline but should look smaller takes `.card-title` (18, sans, 700); otherwise use a lower level. Heading levels do not skip. The landing page's h1 is display size, the one named exception. `.lede` (22) is an intro paragraph, not body text.

## Layout

4px grid (`--space-1` to `--space-9`: 4, 8, 12, 16, 24, 32, 48, 64, 96). Page container 75rem; review screen up to 90rem; prose column 68ch; on the document page (an Operate screen) prose, forms, the status box and cards sit in one 48rem column on the left (`--column-max`) and only a table may run wider; hero h1 20 to 22ch. Section rhythm 64px desktop, 48px mobile. Targets are 44px for primary actions, never under 24px. Below 52rem two-pane layouts stack, PDF first; below 40rem the navigation folds into a Menu disclosure. 200% zoom and 320px width must not scroll sideways. The landing page is short, in this order: headline, one line and two buttons; "Hear the difference" (one equation, two readings, two rows from 48rem, stacked on a phone, no cards inside cards, no badges); "How accurate it is" (two charts, one line, one link); three lines on what it handles; the questions folded. About 300 words are visible before anything is opened; each fact is said once and the detail lives on /limits, /privacy and the guides.

## Elevation & Depth

Flat. Depth comes from 1px borders and surface tints, not shadows (the decision card has none). A summary list is plain: a rule over each pair, the label muted, the value in normal weight. The only shadow vocabulary is the focus halo and a hairline under the page image in review.

## Shapes

4px on controls, tags, inputs and code; 8px on framed containers (cards, panes, notices); 0 on full-width bands, tables and page images. No pills. Numbered marks on the review page image are discs because they mark a point on a page, not because buttons are round.

## Components

Header (brand, nav, Sign in as a secondary button, Menu disclosure; signed in, the workspace links come first: My documents, Courses, Account, then Guides and For accessibility offices), column footer (Product, Trust, Guides, Source) on public pages, a one-line footer of at most six links on signed-in pages and a five-link one on sign-in pages (footer and cancel links are 44px targets), buttons (primary filled, secondary outlined, danger, small), tags (status in words), the document page's status box (tag, words and the one next-step button on one row: "Review N decisions" or "Download the HTML file"), notices, form fields with hint and error, card, stat tile (number, label, set and date, a "how measured" link), two-pane before/after (the job and review screens), "Hear the difference" (the landing page's one equation read two ways: a label, the equation on a small sheet of paper, what a screen reader says in plain text, a 44px Play button; side by side from 48rem), compact comparison chart (two charts and one line of words), comparison table (a collapsed disclosure per topic under 52rem), role rows (a native radio inside a whole-row label, with its description), "On this page" contents, FAQ in native details, data matrix (a table from 40rem, a list on a phone) and retention table for the offices and privacy pages, term and description list for limits, focusable scroll box for any table that can be wider than a phone (`_table_scroll.html`). Buttons live in `controls.css`, shared with the listening player and the showcase. A decision's row of choices comes after the picture, the reading and the fields it decides, and sticks to the bottom of the window on wide screens, so it stays in view while a field is typed in; one button in it is filled (Accept, or Save and accept when there is nothing to accept or a field was changed) and "Save, decide later" is the one quiet one. An optional note the tool accepted offers "Looks right", which records it as checked; the optional list counts "N of M notes checked" with the job page's count. The status line above a decision keeps the height of one notice with its Undo, so the buttons are in the same place before the first decision and after it. On the list and bulk screens a card (picture and proposal) takes the page's width and its sentences keep the 75ch measure; the bulk list has a checkbox per item, ticked by default. The review page pane holds the page's heading, tabs, legend and picture only, and the picture keeps at least 60% of the window; the page's notes follow the pane in the flow, and the marks are not listed a second time under the picture. Keyboard shortcuts are one closed disclosure in the review header. The listening transport sticks to the top. The focus ring is a 3px dark outline with a 5px yellow halo (yellow outline with a dark gap in dark mode, `Highlight` outline in forced colors) and is not to be changed. All are shown on `/style`, each demonstration in a dashed box labeled as an inert example, with the light, dark and forced-color states side by side.

### Field

`templates/components/fields.html` is the one place the classes `field`, `field-error` and `error-message` are written. `field(id, label, error, hint)` is a call block around one control (the control writes the `aria` it is handed: `aria-describedby` to the hint and the message, `aria-invalid="true"` in error); a radio group, a file input or a field inside a card uses its parts (`field_classes`, `field_error`, `field_aria`). A field in error is found without color: a thicker start border on the field and a glyph (a circle with an exclamation mark) before the message, which also starts with a hidden "Error:". In forced colors both use CanvasText and the border is 3px. The upload form's script draws the same line, so the glyph is CSS, not markup. The error summary links to a field by the control's id; keep every id a route, a test or `app.js` names.

### Notice

`templates/components/notices.html` is the one place the classes `notice`, `notice-success`, `notice-warning` and `error-summary` are written: `notice_box(kind, title, body, ...)`, kind `info`, `success`, `warning` or `error`. Success is the ok tint with a circled check (a shape, not color alone) and `role="status"`; a flash passes its kind (`web.deps.flash(..., kind=)`: success for something saved or done, warning for a refusal or something left as it was, info for anything else). `error` is the error summary and the stale-page notice, which take the page's focus as it loads and so carry no `role="alert"` (focus reads them once; an alert as well could read them twice); `_error_summary.html` and `_stale_notice.html` call the macro and stay the only places that use it. The Undo line under a decision (`decision-notice`) and the `notice-names`, `notice-actions` and `notice-excerpt` helpers inside a body are other things. Written to every kind and state on `/style`.

Motion: none by default; 120ms color transitions only under `prefers-reduced-motion: no-preference`.

## Stylesheets

Plain CSS in `src/readablestem/web/static/`, loaded in this order (specificity stays modest; there
are no cascade layers, so what comes later wins between rules of the same weight):

- `tokens.css`: fonts, color (light, dark), type, space, radius, widths, and the shared constants
  below. The showcase site loads it too.
- `controls.css`: the one button component (primary, secondary, danger, the danger outline that opens
  a delete confirmation, small, disabled, link) with its forced-color rules. Shared with the listening
  player and the showcase; no other file styles a button's colors or forced colors.
- `app.css`: the web app. Base (reset, headings, links, focus), then "Components" in the order
  header, footer, actions, tags, card, stat, FAQ, panes, forms, errors, notices, tables, status badges;
  then the review screens, My documents, the job page, page tools, the Symbols screen, the upload
  form, sharing, the comparison guide, the /style page, the landing page, the offices page, limits,
  sign-in, status, confirmations, account, courses, choosing pages, the review list, the comparison
  chart and print. Every component keeps its base, responsive (`@media`) and forced-color rules
  together, in that order; a new rule goes into its component's place, not at the end of the file.
- `listen.css`: the listening player and its transcript (loaded by that page and the showcase).

Shared constants (`tokens.css`):

- Layers: `--z-raised` (1) and `--z-raised-top` (2) order things inside one positioned parent (a sticky
  table heading, the current mark on the page image); `--z-sticky` (5) is a bar stuck to a window edge
  (the review decision bar, the listening transport); `--z-fixed` (30) the phone's Decision / Page bar;
  `--z-skip` (10) the skip link. No bare `z-index` number in `app.css` or `listen.css`.
- `--sticky-offset` (`--space-2`) is the gap the review page column and decision bar keep from the
  window edge; `--listen-sticky` is the listening transport's height, measured by `listen.js` on resize
  and set on the player, which is what an item scrolled into view is placed below (the default is 4rem
  until the script has measured). A media query cannot read a custom property, so the short-window
  breakpoints stay in the stylesheets: the decision bar sticks only in a window at least 40rem high; the
  page column and the transport stop sticking in a window 32rem high or less.
- Paper: `--paper` and `--paper-*` (`--paper-ink`, `--paper-ink-muted`, `--paper-surface`,
  `--paper-border-control`, `--paper-border-subtle`, `--paper-accent`, `--paper-accent-hover`,
  `--paper-focus-outline`, `--paper-focus-halo`, `--paper-err`) are the light palette for anything drawn as
  white paper in either theme (the page image, the table header, the landing page's equation sheets,
  the data-flow diagram). The scope list in `tokens.css` and the places that set one of these alias the
  tokens instead of repeating hex values. White marks drawn on the page image (`#fff` halos and labels) and
  the pixel geometry of the marks stay literal.

## Do's and Don'ts

- Do show the real PDF and the real converted page, with the numbers' sample sizes.
- Do keep any text at 7:1 or better, 14px or larger.
- Do add a forced-colors rule for anything that relies on a background or a shadow.
- Do keep modes honest. Anything marked only by a background also has a border in forced colors; anything marked only by color also has a word or a shape (an error field gets a thick double edge, the filled danger button too). A read-only value a person must see whole wraps; it is not a one-line input. An element that shows the source or the converted page keeps paper colors in dark mode with a visible frame, and what explains marks on paper (the legend) uses the same `--pmark-*` tokens as the marks.
- Don't add a second accent, gradients, glass, eyebrows, section numbers or identical icon-card grids.
- Don't put a colored stripe on one side of a card or notice; use a full border or a top rule.
- Don't use a pill shape, or a radius other than 4 and 8.
- Don't style the converted student HTML from this stylesheet.
