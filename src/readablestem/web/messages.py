"""Plain-English sentences for the pipeline's category codes, for the review screen.

The pipeline records what went wrong as content-free codes (`Check.name` and `Check.code`,
`Fix.reason`) so they can be logged and aggregated. A reviewer should not have to decode
`heading.evidence: heading.weak_evidence`; this module turns each code into one sentence
that says what is wrong and what to look at. The code itself stays available as a small
secondary line for debugging and bug reports.

Every code the pipeline can emit has an entry here: `tests/test_web_review_messages.py`
reads the pipeline's source, collects every check name/code pair and fix reason, and
fails when one has no message (or when a message belongs to a code that no longer
exists). An unknown code still gets a neutral sentence plus the code, never a blank.

Notices (`DocumentResult.notices`, the job page's list beyond the review decisions) have
their own table, `NOTICE_MESSAGES`, one entry per code in `core.types.NOTICE_CODES`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from readablestem.core.types import Check, DocumentResult, Fix, Kind, Notice
from readablestem.pipeline.validate import ALT_MAX_CHARS, ALT_WARN_CHARS, MAX_LATEX_CHARS
from readablestem.web import strings

# Failed checks, keyed by (check name, code). Names are what was checked, codes are what
# went wrong; a code alone can be ambiguous ("empty" LaTeX vs "empty" alt text).
CHECK_MESSAGES: dict[tuple[str, str], str] = {
    # LaTeX source (readablestem.source): a formula LaTeXML could not read
    (
        "source.macro",
        "unknown_command",
    ): "This formula could not be read from the source file as it is (it uses a command this "
    "tool does not know, or a form it cannot convert): correct it or choose "
    f"“{strings.LEAVE_AS_WRITTEN}”.",
    # Word source (readablestem.source.docx_reader): a formula typed with no scripts, and a
    # table whose header row is only the style's first-row flag
    (
        "source.flat_equation",
        "flat",
    ): "This formula was typed with its digits and letters on one line (a2 for a²): check "
    "whether a letter is meant to be raised or lowered, and correct it if so.",
    (
        "source.header_unmarked",
        "default",
    ): "Word does not mark this table's first row as its header (only the table style does): "
    "check that it is one, or choose the header rows.",
    # LaTeX source (readablestem.source.ltx_reader): what a table, heading or figure shows
    # that LaTeX could not read, or a picture that left its table cell
    (
        "source.read",
        "source_formula_unread",
    ): "A formula here uses a command LaTeX does not know, so it is shown as LaTeX code: "
    "correct it, or accept it as it is.",
    (
        "source.read",
        "source_table_picture",
    ): "A cell of this table holds a picture, which follows the table as a figure of its own "
    "and leaves the cell empty: say in the cell what the picture is, or accept the table as "
    "it is.",
    # LaTeX (pipeline.validate.check_latex)
    ("latex.not_empty", "empty"): "The transcription is empty: type the LaTeX for this "
    f"equation, or choose “{strings.KEEP_AS_IMAGE}”.",
    ("latex.length", "too_long"): f"The LaTeX is longer than {MAX_LATEX_CHARS:,} characters, "
    "which usually means more than one equation was transcribed.",
    ("latex.balanced_braces", "unbalanced_braces"): "A { has no matching } (or the other way "
    "round).",
    ("latex.balanced_environments", "unbalanced_env"): "A \\begin{...} has no matching "
    "\\end{...} (or the other way round).",
    ("latex.no_math_delimiters", "math_delimiter"): "The LaTeX contains a $ sign: remove the "
    "$...$ delimiters and keep only the math.",
    ("latex.no_comments", "comment"): "The LaTeX contains a % comment, which hides the rest of "
    "the line (write a percent sign as \\%).",
    ("latex.no_forbidden_commands", "forbidden_command"): "The LaTeX uses a command that could "
    "read files or change settings, so it is never allowed.",
    ("latex.allowed_commands", "unknown_command"): "The LaTeX uses a command that is not on "
    "the list of supported math commands, so look for a typo or rewrite it.",
    ("latex.allowed_commands", "unsupported_ce"): "The chemistry in \\ce{...} is outside what "
    "this tool can read, so write the formula with ordinary LaTeX.",
    ("latex.allowed_environments", "unknown_environment"): "The LaTeX uses an environment "
    "(\\begin{...}) that is not supported.",
    ("latex.command_arguments", "bad_argument"): "A command has an argument in a form that is "
    "not supported, for example a \\hspace width.",
    ("latex.plain_text_arguments", "markup_in_text"): "Text inside \\text{...} contains "
    "characters that would turn into markup.",
    ("latex.converts", "conversion_failed"): "The LaTeX could not be converted to MathML, "
    "often because of a missing argument or a typo.",
    # MathML (pipeline.validate.check_mathml)
    ("mathml.size", "too_large"): "The MathML is far too large for one equation, which "
    "usually means the transcription repeats itself.",
    ("mathml.well_formed", "forbidden_xml"): "The MathML uses XML features that are not "
    "allowed, such as entity definitions.",
    ("mathml.well_formed", "not_well_formed"): "The MathML is not valid XML, so it cannot be "
    "shown.",
    ("mathml.root", "wrong_root"): "The MathML does not start with a <math> element.",
    ("mathml.root", "missing_namespace"): "The MathML has no MathML namespace, so browsers "
    "would not show it as math.",
    ("mathml.root", "nested_math"): "The MathML has a <math> element inside another one.",
    ("mathml.known_elements", "unknown_element"): "The MathML uses an element that is not on "
    "the list of supported ones.",
    ("mathml.safe_attributes", "unsafe_attribute"): "The MathML has an attribute that could "
    "run code or load something, so it is not allowed.",
    ("mathml.safe_attributes", "unknown_attribute"): "The MathML has an attribute that is not "
    "on the list of supported ones.",
    ("mathml.token_content", "markup_in_token"): "A MathML symbol contains other elements "
    "instead of plain text.",
    ("mathml.depth", "too_deep"): "The MathML is nested too deeply to be a real equation.",
    ("mathml.structure", "bad_arity"): "A fraction, root, subscript or similar has the wrong "
    "number of parts, often because an argument is missing.",
    ("mathml.structure", "empty_argument"): "A fraction, root or script has nothing in it, "
    "often because a part of the equation was left out.",
    ("mathml.structure", "empty_token"): "A symbol in the equation is empty, often because a "
    "name or a character was lost in conversion.",
    ("mathml.structure", "lost_row"): "A matrix, system or aligned block has fewer rows than "
    "the LaTeX wrote, so a row was lost in conversion.",
    ("mathml.converted", "unconverted_command"): "Part of the LaTeX was copied through as text "
    "instead of becoming math, often because of an unsupported command.",
    # Equations (pipeline.equation_step)
    ("speech.generated", "speech_failed"): "The spoken version could not be made, though the "
    "equation itself may still be right.",
    ("speech.generated", "speech_empty"): "The spoken version came out empty, though the "
    "equation itself may still be right.",
    ("equation.text_layer", "text_layer_mismatch"): "The symbols in this transcription differ "
    "a lot from the text stored in the PDF, so compare it with the image symbol by symbol.",
    ("equation.text_layer", "symbol_mismatch"): "A letter, digit or Greek letter in this "
    "transcription differs from the text stored in the PDF (a wrong digit, a misread or "
    "missing symbol), so compare it with the image symbol by symbol.",
    ("equation.box_ends", "box_ends"): "This transcription leaves out characters the "
    "PDF stores at the start or the end of the formula. They may be the text beside it or a "
    "part of it, so check in the image that nothing of the formula is missing at its start or "
    "its end.",
    ("equation.text_layer_numbers", "number_mismatch"): "A number differs from the text stored "
    "in the PDF: the digits are the same but make a different number (36 for 63, 9.81 for "
    "98.1, a decimal point or an exponent moved), so compare the numbers with the image.",
    ("equation.text_layer_case", "case_mismatch"): "A capital letter is small here, or a small "
    "letter is a capital, compared with the text stored in the PDF (W for w, S for s), so "
    "compare the letters with the image.",
    ("equation.text_layer_signs", "sign_mismatch"): "A sign, relation or arrow differs from "
    "the PDF (a minus missing or added, ± read as +, =, <, ≤ or ≈ mixed up, a vector arrow "
    "dropped), so look at the minus signs, plus/minus, relations and arrows.",
    ("equation.text_layer_accents", "accent_mismatch"): "An accent differs from the PDF (a hat "
    "or tilde dropped or added, or a tilde for a hat, a check for a breve), so look at "
    "the marks over the letters in the image.",
    ("equation.drawn_marks", "mark_mismatch"): "A bracket, comma, dot, prime or other mark differs "
    "from the characters drawn in the PDF (one dropped, added or changed), so look at the "
    "brackets, punctuation and dots in the image.",
    ("equation.text_layer_species", "species_mismatch"): "A formula, charge, state or arrow "
    "differs from the PDF (a count, element or minus sign changed, a reaction cut short, or "
    "a neighboring word taken in), so compare each formula with the image.",
    ("equation.text_layer_style", "style_mismatch"): "A style that carries meaning differs "
    "from the PDF (a bold vector or double-struck letter shown plain, or the reverse), so look at "
    "those letters.",
    ("equation.text_layer_style", "course_notation_mismatch"): "The course's notation says "
    "this letter is written bold, and the reading has it plain. Look at the image, and at the "
    "notation the instructor gave.",
    ("equation.glyph_style", "glyph_style_mismatch"): "A letter's style differs from the PDF's "
    "font (upright in the PDF but italic here, bold against bold italic, plain against "
    "script or double-struck), so compare those letters with the image.",
    ("equation.text_layer_style", "style_cosmetic"): "A letter's style differs from the PDF "
    "only where it does not change the meaning (a bold subscript or digit, or a style such "
    "as double-struck that the PDF's text cannot show), so this was accepted as it is.",
    ("equation.page_reading", "page_reading_mismatch"): "Reading the crop and reading the "
    "whole page gave different answers, so compare this equation with the page symbol by symbol.",
    ("equation.page_reading", "reader_crop_mismatch"): "Reading the whole page and "
    "reading a close-up of this equation's box gave different answers, so compare each with "
    "the picture symbol by symbol and pick the one that is right.",
    ("equation.witness_added", "witness_added"): "A second reading of the page found a "
    "formula here that was not read before, so look at whether it is a formula and is read "
    "correctly.",
    ("equation.witness_extent", "witness_extent_differs"): "A second reading of the page "
    "marks this formula's boundaries differently, so look at where the formula starts and ends.",
    ("equation.witness_reading", "witness_mismatch"): "A second reading of the page reads "
    "this formula differently, so compare both readings with the image.",
    ("equation.flag_policy", "flag_policy"): "Readings of this kind are wrong more often than "
    "others, though no check found a problem here, so compare it with the image symbol by "
    "symbol.",
    ("equation.no_text_layer", "no_text_layer"): "This equation is a picture, so the PDF holds "
    "no text to check the transcription against: compare it with the picture symbol by "
    "symbol.",
    # The reading was not compared with the PDF's own text, and why (`equation_step.not_compared`).
    ("equation.not_compared", "no_characters"): "The PDF holds no text for this equation, so "
    "the reading was not checked against it: compare it with the picture symbol by symbol.",
    ("equation.not_compared", "unmapped_characters"): "The PDF's font does not say which "
    "characters these are, so the reading was not checked against the PDF's text: compare it "
    "with the picture symbol by symbol.",
    ("equation.not_compared", "no_usable_characters"): "The PDF's text for this equation holds "
    "only signs and punctuation, so the reading was not checked against it: compare it with "
    "the picture symbol by symbol.",
    ("equation.not_compared", "bold_letter"): "This bold letter was written from the PDF's own "
    "text and no reading of the picture was made, so there was nothing to compare.",
    # A page converted from an image (pipeline.image_page, ADR 0007)
    ("image_page.no_text_layer", "image_page"): "This was read from an image of the page, so "
    "nothing in the PDF can confirm it: compare it with the original page.",
    ("image_page.read_confidence", "read_medium"): "The reader was not sure of every word or "
    "symbol here and used the context to settle some, so compare it with the original page.",
    ("image_page.read_confidence", "read_low"): "Part of this was hard to read, so compare "
    "it with the original page and correct what is wrong.",
    ("image_page.second_reading", "second_reading_differs"): "The line was read a second time "
    "from a picture of it alone and the two readings differ, so compare this with the original "
    "page symbol by symbol.",
    ("image_page.second_reading", "second_reading_agrees_unsure"): "The line was read a second "
    "time from a picture of it alone and the readings agree, but that reading was not sure of "
    "every symbol either, so compare this with the original page.",
    ("image_page.second_reading", "second_reading_agrees"): "The line was read a second time "
    "from a picture of it alone and both readings agree; the page is still the only thing "
    "that can confirm them.",
    # A second reader's reading of a handwritten equation (pipeline.image_page_reconcile)
    ("image_page.second_reader", "second_reader_differs"): "A second reader looked at the "
    "picture of this equation and read it differently, so compare it with the original page "
    "symbol by symbol.",
    ("image_page.second_reader", "second_reader_agrees"): "A second reader looked at the "
    "picture of this equation and read it the same way; the original page is still the only "
    "thing that can confirm it.",
    ("image_page.maths_always_checked", "maths_checked"): "This was read from an image and holds "
    "math, and every such block is checked, however sure the reader was: compare each formula "
    "with the original page symbol by symbol.",
    ("image_page.illegible", "illegible"): "Some of this could not be read and is marked "
    "[illegible]: look at the original page and write what it says.",
    ("image_page.inline_math", "inline_math_invalid"): "A formula in this text could not be "
    "converted and is shown as its LaTeX in square brackets: look at the original page and "
    "correct it.",
    ("image_page.single_reading", "single_reading_no_box"): "The place of this equation on "
    "the page could not be found, so it was read once, from the whole page, and not read "
    "again from its own picture: compare it with the original page symbol by symbol.",
    ("equation.reader_reading", "reader_reading"): "This equation was read from the page by the "
    "page reader, which had the PDF's text beside the picture, and was not read again from a "
    "picture of the equation alone: compare it with the original page symbol by symbol.",
    ("image_page.single_reading", "single_reading_reader"): "This equation has one reading, the "
    "page reader's, and no second reading from its own picture: compare it with the original "
    "page symbol by symbol.",
    ("image_page.single_reading", "single_reading_crop_failed"): "The picture cut out for this "
    "equation did not show an equation (its place on the page may be off), so this is the "
    "reading from the whole page, not read again: compare it with the original page symbol by "
    "symbol.",
    ("image_page.omitted_region", "omitted_region"): "There is writing here that nothing in "
    "the converted page accounts for, so the reading probably left it out: look at the picture "
    "of this part of the page, then write what it says or keep it as an image.",
    (
        "page_reader.doubt",
        "reader_doubt",
    ): "The reader was not sure of something here: what it was unsure of is listed with the "
    "other way it may read. Look at the original page and correct the words or the formula if "
    "it is wrong.",
    ("page_reader.omitted_words", "words_omitted"): "Some words that are on this page may be "
    "missing from the reading. This note is about the whole page, not this item: compare "
    "the converted page with the original and add what is missing.",
    ("page_reader.not_enough", "description_not_enough"): "The reader says a description cannot "
    "give a student what this picture is for. Look at the original page: add what is missing, "
    "or ask for a tactile or data version.",
    ("image_page.case_check", "case_mismatch"): "A letter here is written taller or shorter than "
    "the capital or small letter it was read as, so compare the case of each letter with the "
    "picture.",
    ("image_page.script_check", "script_lost"): "The ink has a small raised or lowered mark that "
    "the reading shows as an ordinary symbol, or leaves out, so look for a missing power or "
    "subscript.",
    ("image_page.script_check", "script_added"): "The reading has a power or subscript on a "
    "symbol that is written at full size on the line, so look at whether it should be there.",
    ("image_page.script_check", "script_moved"): "A power is written as a subscript here, or the "
    "reverse, so look at which way each small mark sits.",
    ("table.no_text_layer", "no_text_layer"): "This table was read from an image of the page, "
    "so nothing in the PDF can confirm its cells: compare every value with the original.",
    ("equation.region", "half_fraction"): "The part of the page this equation was read "
    "from ends at a fraction bar and may hold only the top or the bottom of a fraction, so "
    "compare it with the page and write the whole fraction if part is missing.",
    ("equation.pdf_correction", "glyph_reconciled"): "One symbol was corrected from the PDF's "
    "text, which names it exactly, and the reading before the correction is kept in the record.",
    ("equation.pdf_correction", "unit_dropped"): "A unit that the PDF sets outside the "
    "formula was taken out of the reading, which is kept as it was in the record.",
    ("equation.pdf_correction", "slash_kept"): "The PDF prints a slash here, so it is written as "
    "a slash and not as a fraction, and the reading before is kept in the record.",
    ("equation.pdf_correction", "number_dropped"): "The equation number printed beside this "
    "display was taken out of the formula and kept as its number, and the reading before is kept "
    "in the record.",
    # Only results made before the main model read every equation first carry this note.
    ("equation.single_reading", "single_reading"): "In this older result the smaller model "
    "read this equation once, and its answer passed every check, so it was accepted as it "
    "stood. Newer conversions have the main model read every equation.",
    ("equation.fallback_reading", "fallback_answer"): "The main model could not answer, so "
    "another model read this equation. Its answer passed every check, so it was accepted, "
    "but it is worth a look.",
    ("equation.fallback_reading", "fallback_not_reread"): "The main model could not answer, so "
    "another model read this equation, and a check wanted a second reading from the main "
    "model that could not be made: compare it with the image symbol by symbol.",
    ("equation.not_equation", "not_equation_unconfirmed"): "A model other than the main "
    "one judged that this is not an equation, and the main model could not be asked to confirm "
    "it: look at the image.",
    # Alt text (pipeline.validate.check_alt)
    ("alt.decorative", "decorative_with_text"): "A decorative figure must have empty alt "
    "text, so clear the text or uncheck Decorative.",
    ("alt.not_empty", "empty"): "The alt text is empty: describe the figure, or mark it as "
    "decorative.",
    ("alt.length", "too_long"): f"The alt text is long: aim for {ALT_WARN_CHARS} characters or "
    f"fewer (over {ALT_MAX_CHARS} it cannot be saved).",
    ("alt.no_redundant_prefix", "redundant_prefix"): "The alt text starts with words like "
    '"image of", which screen readers already say, so start with what it shows.',
    ("alt.not_filename", "filename"): "The alt text looks like a file name, so describe what "
    "the figure shows instead.",
    ("alt.no_bidi_controls", "bidi_control"): "The alt text contains invisible characters that "
    "reverse the reading direction, so retype it without them.",
    ("alt.no_url_or_markup", "url_or_markup"): "The alt text contains a web address, HTML or "
    "a LaTeX command, so use plain words instead.",
    ("alt.not_placeholder", "placeholder"): 'The alt text is a placeholder (like "image" or '
    '"Figure 2") and says nothing about the figure.',
    ("alt.not_caption_copy", "caption_copy"): "The alt text repeats the caption, which is read "
    "out anyway, so say what the figure shows instead.",
    # Figures (pipeline.figure_step)
    ("figure.decorative_consistency", "decorative_conflict"): "The figure was marked "
    "decorative but looks like it carries information (a chart, a caption or a "
    "description), so look at it before hiding it from screen readers.",
    ("figure.second_check", "second_check_mismatch"): "A second automated check found a "
    "possible mismatch between the alt text and the image; worth a look.",
    # Decoration with evidence only (pipeline.decoration, WS6.4)
    ("figure.decoration", "decoration_unproven"): "Only the model says this figure is "
    "decoration: it is not repeated on the pages and is not a rule, so students hear "
    '"Figure not described" until you decide. Describe it, or accept that it is decoration.',
    ("figure.decoration", "decoration_by_rule"): "The figure could not be read, and it is "
    "decoration by its shape or because it repeats on the pages, so screen readers skip it; "
    "worth a look.",
    # Tables (pipeline.table_step)
    ("table.grid", "grid_invalid"): "The rebuilt table's cells overlap, leave gaps or reach "
    "outside the table, so compare its rows and columns with the image.",
    ("table.headers", "header_problem"): "The header cells look wrong (a header below the "
    "data, a data cell among the headers, or a header that runs into the data), so look at which "
    "cells are headers.",
    ("table.headers", "no_headers"): "No cell is marked as a header, so screen readers cannot "
    "say what each value means: mark the header row or column.",
    ("table.grid_agreement", "grid_size_differs"): "The model and the PDF's own layout found "
    "a different number of rows or columns, so look at whether a row or column is missing, split "
    "or merged.",
    ("table.grid_agreement", "spans_differ"): "The model and the PDF's own layout disagree on "
    "which cells are merged across rows or columns, so look at the merged cells.",
    ("table.cell_text", "text_mismatch"): "A word or number in the rebuilt table differs from "
    "the text stored in the PDF (missing, added twice or changed), so compare the cells with "
    "the image.",
    ("table.cell_text", "cell_mismatch"): "Every word and number is in the right row, but one "
    "sits in a different column than in the PDF (an empty cell left out, or two values "
    "swapped), so compare each row's cells with the image.",
    ("table.cell_text", "row_mismatch"): "Every word and number is there, but one sits in a "
    "different row than in the PDF, so compare the rows with the image.",
    ("table.cell_text", "whitespace_differs"): "The cells match the text stored in the PDF "
    "once spacing is ignored, so this was accepted as it is.",
    ("table.cell_text", "no_pdf_text"): "The PDF stores no text for this table to compare "
    "the cells with, so compare every value with the image.",
    ("table.edge_text", "text_at_edge"): "There is text right under this table, in the same "
    "size and lined up with one of its columns, that is not in a cell: probably the rest of a "
    "wrapped cell, so compare the last row with the image.",
    ("table.math", "invalid_latex"): "The math in a cell could not be converted, so that "
    "cell shows plain text instead: compare it with the image.",
    ("table.math", "flattened_maths"): "Some cells of the grid read from the PDF hold math "
    "that its text gives flat (a fraction, or an accent such as a vector arrow), so the "
    "table cannot be used as it is: write those cells as LaTeX, or keep the image.",
    ("table.math_symbols", "symbol_mismatch"): "A letter, digit or Greek letter in a math "
    "cell differs from the text stored in the PDF, so compare that cell with the image "
    "symbol by symbol.",
    ("table.math_signs", "sign_mismatch"): "A sign or relation in a math cell differs from "
    "the PDF (a minus missing or added, ± read as +, = and ≈ mixed up), so look at the signs in "
    "the math cells.",
    ("table.math_style", "style_mismatch"): "A style that carries meaning differs from the "
    "PDF in a math cell (a bold vector read as a plain letter, or the other way round), so look "
    "at those letters.",
    ("table.math_style", "style_cosmetic"): "A letter's style in a math cell differs from "
    "the PDF only where it does not change the meaning, so this was accepted as it is.",
    ("table.cell_reading", "differs_from_table_reading"): "This formula is also a cell of a "
    "table, and the table's own reading of that cell is different, so compare both with the "
    "image and keep the one that is right.",
    ("table.row_headers", "row_headers_dropped"): "A column of row labels comes after data "
    "cells and could not be used as one, so the table has no row headers: look at whether each "
    "value can still be found by its row.",
    # The grid has the header rows the PDF's layout shows, or none (`table_step.layout_headers`):
    # the sentence names no header, and `no_headers` asks for the choice when there is none.
    ("table.source", "local_grid"): "No model could read this table, so this is the grid "
    "built from the PDF's own text: compare it with the image.",
    ("image_page.fallback_reading", "fallback_not_reread"): "The main model could not read this "
    "scanned page, so another model did, and nothing else read it again: compare what was "
    "made of this part of the page with the image.",
    ("table.fallback_reading", "fallback_not_reread"): "The main model could not read this "
    "table, so another model did, and nothing else read it again: compare it with the image, "
    "cell by cell.",
    ("table.too_long", "fallback_not_reread"): "This table is too long for the main model to read "
    "whole, so another model read it and nothing else read it again: compare it with the "
    "image, cell by cell.",
    ("table.kind", "written_as_text"): "The model judged that this is not a table of data, so "
    "students get its text in reading order; if it is one, use the grid read from the PDF.",
    ("table.kind", "numbers_not_a_table"): "The model judged that this is not a table of data, "
    "but its cells hold numbers, so this is the grid built from the PDF's own text: compare it "
    "with the image.",
    # Long descriptions and chart data tables (pipeline.figure_step, long descriptions on)
    ("figure.data_values", "values_from_image"): "A data table was read from the picture, so "
    "its values may be off, or may not match the numbers the PDF itself prints there; it is "
    "added only if you choose to after looking at them.",
    ("figure.values_checked", "values_printed_unchecked"): "The model says this chart's values "
    "are printed on it, and nothing in the PDF's own text could confirm that: compare the data "
    "table with the picture.",
    ("figure.fallback_reading", "fallback_answer"): "The main model could not answer, so "
    "another model described this figure. Its answer passed every check, so it was accepted, "
    "but it is worth a look.",
    ("figure.fallback_reading", "fallback_not_reread"): "The main model could not answer, so "
    "another model described this figure, and nothing can check a description against the file: "
    "compare it with the image.",
    ("figure.transcription", "picture_writing_lost"): "This picture holds writing, a table or "
    "values printed on it that could not be copied out (the answer was too long or could not be "
    "used), so students who cannot see it get none of it. Nothing was copied: write what it says "
    "in the long description box below, then choose \u201cSave and accept\u201d. "
    "\u201cSave, decide later\u201d keeps the figure waiting.",
    ("figure.long_description", "long_description_unsure"): "Part of the figure was hard "
    "to read, so the longer description may be wrong in places; worth a look.",
    ("figure.source_alt", "source_alt_unchecked"): "No description from the model was usable, "
    "so this is the alt text the PDF's own tags give the picture: compare it with the image"
    ".",
    # Headings (pipeline.heading_step)
    ("heading.text", "heading.empty_text"): "This heading has no text, so it cannot be used "
    "as a heading.",
    ("heading.outline", "heading.level_repaired"): "The level was changed so the outline does "
    "not skip a level, so look at whether it fits the sections around it.",
    ("heading.evidence", "heading.weak_evidence"): "Only weak signs say this is a heading "
    "(bold at body size, no larger font or section number), so look at whether it is a label in "
    "the text, not a heading.",
    ("heading.all_caps", "heading.all_caps"): "The text is all capitals, which is often a "
    "label or running header rather than a section heading.",
    ("heading.length", "heading.very_short"): "The text is very short, which is often a label "
    '(like "Ex.") rather than a section heading.',
    ("heading.sentence", "heading.sentence_like"): "It reads like a sentence or a lead-in "
    "(it ends in a full stop, a question mark or a colon), not a title: decide whether it is "
    "a heading or just bold text.",
    ("heading.numbered", "heading.numbered_unconfirmed"): "It is a numbered line that may be a "
    "section title, but the numbers do not look like a run of sections (they do not start at "
    "1 or 2, or the line is long): decide whether it is a heading or just text.",
    ("heading.list_like", "heading.list_like"): 'It starts like a numbered list item ("1.", '
    '"A)"), so it may be part of a list rather than a heading.',
    # Whole-document checks of the output HTML (pipeline.html_checks)
    ("html.lang", "missing_lang"): "The document does not say which language it is in.",
    ("html.title", "missing_title"): "The document has no title.",
    ("html.main", "main_count"): "The document should have exactly one main region.",
    ("html.heading_order", "heading_skip"): "The headings skip a level (for example from "
    "level 1 straight to level 3).",
    ("html.heading_text", "empty_heading"): "A heading in the document is empty.",
    ("html.img_alt", "img_missing_alt"): "An image in the document has no alt attribute.",
    ("html.img_alt_content", "empty_alt_content"): "An image in the document has empty alt "
    "text but is not marked as decoration, so screen readers skip something that may carry "
    "content.",
    ("html.unique_ids", "duplicate_id"): "Two elements in the document share an id, which can "
    "break links and confuse screen readers.",
    ("html.list_structure", "list_structure"): "A list in the document is malformed (an empty "
    "item, or a list inside a paragraph), so screen readers may not announce it as a list.",
    ("html.math_display", "math_missing_display"): "An equation does not say whether it sits "
    "in the text or on its own line.",
    ("html.self_contained", "external_resource"): "The document loads something from another "
    "site, but it should work on its own.",
    ("html.wording", "banned_wording"): "The document text promises more than this tool can "
    "back up (for example that it meets a legal standard).",
    # Tables in the output HTML (pipeline.html_checks, tables-step block)
    ("html.table_headers", "table_no_headers"): "A data table in the document has no header "
    "cells, so screen readers cannot say what its values mean.",
    ("html.table_header_scope", "th_without_scope"): "A header cell in a table does not say "
    "whether it labels a row or a column.",
    ("html.table_header_text", "empty_th"): "A header cell in a table is empty.",
    ("html.table_caption", "table_caption_missing"): "A table's caption (Table N) sits in the "
    "text beside it instead of being the table's own caption.",
    ("html.table_layout", "layout_table"): "A table in the document is used only to lay out "
    "text, but tables should hold data that is read across rows and columns.",
    # Links, language and colour in the output HTML (pipeline.html_checks, text work)
    ("html.link_text", "empty_link"): "A link in the document has no text, so screen "
    "readers cannot say where it goes.",
    ("html.link_href", "unsafe_link"): "A link in the document is not a web or email address "
    "or a place in the document itself.",
    ("html.lang_tags", "invalid_lang"): "A language marked in the document is not a valid "
    "language code.",
    ("html.text_contrast", "low_contrast"): "Some colored text is too light to read easily "
    "on the white background.",
    ("html.characters", "unreadable_character"): "Some characters in the document are not "
    "text (a symbol the PDF gives no letter for, or a damaged character), so a screen reader "
    'would say nothing or "question mark" there. Students see "[unreadable character]" in '
    "each place instead; compare those places with the PDF.",
    # A page kept as a picture for unread content (pipeline.html_checks, F-451)
    ("html.sentence_holes", "sentence_hole"): "A sentence on a page that could not be read in "
    "full has a gap where something is missing, often an equation drawn as lines, so a screen "
    "reader reads the sentence with nothing in its place. Students are told so at the start "
    "of that page's text; compare the text with the picture of the page.",
    ("axe", "skipped"): "The automatic accessibility check (axe-core) was skipped because no "
    "browser was available.",
    ("axe", "axe_error"): "The automatic accessibility check (axe-core) could not run on the "
    "output.",
}

# axe-core reports its own rule ids ("color-contrast"); they become checks named
# "axe.<rule>" with the rule as the code (pipeline.html_checks.violations_to_checks).
AXE_RULE_PREFIX = "axe."
AXE_RULE_MESSAGE = (
    'The automatic accessibility check (axe-core) reported a problem with its rule "{rule}".'
)

# Fix.reason: why there is no usable proposal (ABSTAINED or FAILED).
REASON_MESSAGES: dict[str, str] = {
    # Equation and figure steps
    "low_confidence": "The model was not sure enough to make a proposal, so write one "
    "yourself or keep the original.",
    # (A box the main model judged is no equation goes back to the PDF's words, or to a
    # figure, with nobody asked; this is what is left: a table's cell, a mark inside a line
    # with no characters, a cheap model's verdict the main model could not confirm.)
    "not_equation": "The model judged that this is not an equation: if it is, type the LaTeX, "
    f"and if not, choose “{strings.KEEP_AS_IMAGE}”.",
    # An equation read from a PDF, and a formula of a LaTeX or Word source that could not be
    # converted and has no proposal of ours (`source.ltx_reader.equation_fix`): the same words
    # are true of both, so they name neither the model nor the image.
    "invalid_latex": "The LaTeX for this equation failed a required check (listed below), so "
    "correct it or keep the original.",
    "invalid_alt": "The model's alt text failed a required check (listed below), so write new alt "
    f"text or choose “{strings.KEEP_WITHOUT_DESCRIPTION}”.",
    # f"model_{outcome}" for every models.base Outcome: no usable answer from any attempt
    "model_ok": "The model answered, but its answer could not be used.",
    "model_refused": "The model declined to answer for this item.",
    "model_invalid_output": "The model's answer was not in the expected format.",
    "model_timeout": "The model did not answer in time.",
    "model_api_error": "The model service returned an error.",
    "model_budget_exceeded": "The spending limit was reached before this item could be sent "
    "to the model.",
    "model_skipped": "No model was asked about this item.",
    # Heading step
    "heading.empty_text": "This heading has no text, so it cannot be used as a heading.",
    # A paragraph or list item layout doubts (`pipeline.notices.text_decisions`): the proposal
    # is its own text, as the PDF gives it.
    "text.rtl_order": "This text is written right to left (Arabic or Hebrew). The PDF may store "
    "its words in a different order from the one they are read in, so compare them with the "
    "original: if they read right, choose Looks right; if not, change the words.",
    "text.option_labels": "Answer options (A, B, C and so on) run together in one paragraph or "
    "list item, so a screen reader reads them as one block. If each option can still be told "
    "from the next, choose Looks right; if not, split it into one part for each option with "
    "“Split this paragraph into separate parts” in the page tools, or change the words.",
    "text.not_on_page": "The words of this paragraph or list item are not in the page students "
    "are given. They are shown here as the PDF has them: read them against the original, and "
    "add them back with the page tools if students need them.",
    # Table step (pipeline.table_step)
    "table_not_rebuilt": "This table is kept as an image of the original, so screen readers "
    "cannot read its cells: keep it as an image or rebuild it as a table yourself.",
    "not_data_table": "The model judged that this is not a table of data (for example text "
    "set out in boxes), so the image is kept: rebuild it as a table yourself if it is one.",
    "invalid_table": "The model's answer could not be made into a table, so the image is "
    "kept: rebuild it as a table yourself or keep the image.",
    # Orchestrator (pipeline.run)
    "internal_error": "Something went wrong while this item was processed, so the original "
    "is kept, but you can still fill it in yourself.",
    "crop_error": "The image of this item could not be cut out of the PDF, so the model never "
    "saw it.",
    # LaTeX source (readablestem.source)
    "source_figure_missing": "This figure has no picture this tool could read from the "
    "LaTeX project (a drawing made in LaTeX, a missing file or a format it does not "
    "read), so describe it yourself.",
    # f"budget_{scope}" for every BudgetExceeded scope (core.budget, web.worker)
    "budget_daily": "Today's spending limit was reached before this item was converted.",
    "budget_job_usd": "This document's spending limit was reached before this item was converted.",
    "budget_job_calls": "This document's limit on model calls was reached before this item "
    "was converted.",
    # The handwriting readers' own share of the budget (models.math_readers.engine.ReaderBudget).
    # A note on a fix that stands, never the reason of a failed one: `run._budget_scope` stops the
    # job on a failed fix with a budget_ reason.
    "budget_reader_usd": "The second reading of this expression was skipped because its share of "
    "this document's budget was used, so the first reading stands and still needs your decision.",
    "budget_cancelled": "The conversion was stopped before this item was converted.",
    "budget_unknown": "A spending limit was reached before this item was converted.",
    # Pages and handwriting kept as images before any model work (pipeline.page_type).
    # Final wording for the beta (handwriting design, section 3.3).
    "handwritten_page": "This page is handwritten and was not converted, so it is kept as an "
    "image, marked “Not converted” (upload again with “Convert scanned or handwritten pages” "
    "checked).",
    "scanned_page": "This page is a scanned image and was not converted, so it is kept as an "
    "image, marked “Not converted” (upload again with “Convert scanned or handwritten pages” "
    "checked).",
    "unread_page": "Nothing on this page could be read as text, so the page is kept as an "
    "image, marked “Not converted”.",
    "page_read_failed": "This page could not be read, so it is kept as an image, marked "
    "“Not converted”. The rest of the document was read.",
    "page_not_rendered": "This page could not be shown, so nothing was read from it and the "
    "file says so, marked “Not converted”. The rest of the document was read.",
    "handwriting_on_page": "This is handwriting on a typed page and this tool does not "
    "convert handwriting on typed pages, so it is kept as an image after the typed text.",
}

# DocumentResult.notices: one sentence per notice code for the job page's list ("Not
# handled in this file" and "Worth a look"; core.types.Notice). Kept apart from the
# check and fix-reason tables because a notice is not a review decision. Every code in
# core.types.NOTICE_CODES has an entry (tests/test_web_review_messages.py).
NOTICE_MESSAGES: dict[str, str] = {
    "table_not_rebuilt": "A table is kept as an image of the original, so screen readers "
    "cannot read its cells.",
    # Pages and hidden text (pipeline.page_type). "{count}" is replaced by the number of
    # characters (web.job_page). Final wording for the beta (handwriting design, 3.3).
    "scanned_page": "A scanned image, not converted: the page is kept as an image.",
    "handwritten_page": "Handwritten, not converted: the page is kept as an image.",
    "unread_page": "Drawings or writing this tool could not read, not converted: the page is "
    "kept as an image, after any text read from it.",
    "page_read_failed": "This page could not be read, so it is kept as an image. The rest of "
    "the document was read.",
    "page_not_rendered": "This page could not be shown, so nothing was read from it. The rest "
    "of the document was read: compare the file with the original.",
    "handwriting_on_page": "Handwriting on a typed page: the typed text was converted, and "
    "the handwriting is kept as an image after it.",
    "ocr_text_layer_ignored": "Hidden text that a tablet or a text recognition (OCR) program "
    "guessed from the page ({count} characters) was not used.",
    "drawings_not_analysed": "The drawings on this page were not analyzed, so handwriting on "
    "it may be missing: compare the page with the original.",
    "tables_not_searched": "The search for tables was cut short on this page, because the "
    "time this document has for it ran out, so a table here may be read as plain text: compare "
    "the page with the original.",
    "hidden_text_ignored": "Some text in the PDF ({count} characters) cannot be seen when "
    "the page is shown or printed, so it was left out: if students need it, add it to your "
    "source file and upload that again.",
    "hidden_text_check": "This page has a lot of text ({count} characters) that cannot be seen "
    "when the page is shown or printed, so it was left out. It may be words the page needs, "
    "such as text drawn as shapes: compare the page with the original. If students need it, "
    "add it to your source file and upload that again.",
    "file_cut_off": "This file looks cut off: its last pages are empty, so the rest is not in "
    "the converted file. Upload a fresh copy, or continue with the pages before them.",
    "file_repaired": "This PDF was damaged, and the tool had to repair it to open it. Compare the "
    "converted file with the original: a page that is empty in the PDF may have "
    "lost its content.",
    "structure_ignored": "This PDF's tags (its own record of headings, pictures and their "
    "descriptions) were not used. It was read like an untagged file, so a description the "
    "PDF gives a picture is not carried over. Compare the converted file with the original.",
    "code_block": "Program code is kept as a code block with its line breaks and "
    "indentation, without highlighting.",
    "footnote": "A footnote is kept where it falls in the text; its mark in the text links "
    "to it where the mark could be found.",
    "colour_reference": "The text refers to a color (for example, shown in red), so add "
    "a cue that does not depend on seeing the color.",
    "colour_used": "Passages printed in color: {count}. The converted file does not keep "
    "color. If a color carries a meaning here (for example, answers in red), say that "
    "meaning in words.",
    "table_header_missing": "This table goes on from the page before, but its columns could not "
    "be given the header of the first part, so a screen reader cannot name them. Look at the "
    "table and set its header row.",
    "table_header_carried": "This table goes on from the page before and has no header row "
    "of its own, so students get it with the header row of the part before it. Look at whether it "
    "is the same table. If it is not, set this table's own header row.",
    "colour_only": "A figure tells things apart by color alone, so add labels or patterns "
    "that do not depend on seeing the color.",
    "scripts_flattened": "Raised or lowered text here (an exponent, a charge, a subscript) "
    "could not be kept and is written on the line, so look at whether it reads right.",
    "layer_words_noted": "Pages where the reading had left out words that the PDF's own text "
    "has: {count}. The words were put back, and the review page notes each place. Students do "
    "not see these notes; compare each place with the PDF.",
    "struck_text": "Text struck through on the page is kept, shown struck through and read "
    "out as deleted: if students no longer need it, take it out with the page tools.",
    "struck_not_kept": "Something in this table or equation is struck through on the page. The "
    "converted file cannot show that here, so it reads as ordinary text: compare it with the PDF"
    ", and take out what students no longer need.",
    "form_fields": "This PDF is a fillable form. Its fields are written out as text (a blank, a "
    "box with its state, or the value filled in), and the converted file cannot be filled in: "
    "keep the PDF for students who need to fill it in.",
    "annotations_read": "This tool cannot tell which comments in the PDF were written for "
    "students. All of them ({count}) are in this file, as paragraphs that start “Note on the "
    "page:”, so read them before you post it. To leave one out, upload a copy of the PDF "
    "without that comment, or leave its page out.",
    "attachments_not_converted": "Files attached to this PDF ({count}) are not converted and "
    "are not in this file. Give students the original PDF, or the files themselves, if they "
    "need them.",
    "option_labels": "Answer options (A, B, C and so on) run together in one paragraph or list "
    "item, so a screen reader reads them as one block: look at whether each option can be told "
    "from the next, and split it into parts with the page tools, or change the words, if not.",
    "rtl_text": "This text is written right to left (Arabic or Hebrew). The PDF may store its "
    "words in a different order from the one they are read in, so the words may be out of "
    "order: compare it with the original.",
    "text_not_on_page": "The words of a paragraph or list item are not in the page students are "
    "given: read them against the original, and add them back with the page tools if students "
    "need them.",
    "link_scheme_dropped": "A link in the PDF was not kept because it was not a web or "
    "email address.",
    "link_text_unclear": "A link's text does not say where it goes (for example, click "
    "here), so reword it.",
    "lang_detected": "The language of the document was detected from its text, so look at whether "
    "it is right.",
    "lang_assumed": "The language of this document could not be found: the PDF does not say "
    "which it is in and the text is too short to tell, so English is assumed. Confirm the "
    "language before you post it, because a screen reader reads the whole file in its voice.",
    "lang_mixed": "No one language makes up most of this document, so the one with the most "
    "text is used for the whole file and passages in other languages are marked. Confirm the "
    "language before you post it, because a screen reader reads the file in its voice.",
    "long_description_missing": "A complex figure, such as a chart or a diagram, has no "
    "long description yet.",
    "picture_writing_not_transcribed": "A picture holds writing (text, handwriting, equations, "
    "code or a table) that is described here and not written out, so a student who cannot see "
    "the picture does not get the words. Compare it with the picture, and write the text in the "
    "figure's long description if students need it word for word.",
    "image_page_converted": "A scanned or handwritten page was converted from an image of "
    "it: nothing in the PDF can confirm the reading, so compare it with the original, which "
    "is kept with the page.",
    "image_page_layer_differs": "The text that a scanning program stored on a scanned page has "
    "words that the reading of the page lacks, so some of the page's text may be missing: "
    "compare the page with the original, which is kept with it.",
    "second_reader_unavailable": "A second reader could not read some handwritten equations, "
    "so they have only the first reading, and each one is still a decision for you.",
    "page_order_stopped": "The budget for this document ran out before the model could "
    "check the reading order of this page, so the page keeps the order this tool's rules "
    "found. Check that its columns, notes and headers are read in the right order.",
    "page_order_unchecked": "The model's reading order for this page could not be used (its "
    "answer did not pass this tool's check, or the page could not be sent to it), so the page "
    "keeps the order this tool's rules found. Check that its columns, notes and headers are "
    "read in the right order.",
    "second_reader_budget": "The second reader's share of this document's budget ran out before "
    "some handwritten equations, so they have only the first reading, and each one is still a "
    "decision for you.",
    "page_omitted": "You left this page out of the student file and of the review, and the "
    "file says that it is not there.",
    # "{count}" is the number of paragraphs or list items left out of this page.
    "block_omitted": "Paragraphs or list items you left out of this page ({count}) are not in "
    "the student file, and the file says so. They are still listed in the page's tools, each "
    "with “Put it back”.",
    "source_error": "A formula in the LaTeX source uses a command LaTeX does not know, so it "
    "is shown as it was written and is a decision for you.",
    "source_unread": "This tool could not read part of the source file, so it is not in the file.",
    # "{count}" is the number of problems, pictures or pages.
    "source_unplaced": "LaTeX reported {count} problems that could not be matched to a place in "
    "the converted file, so nothing there says where they are: read the file against your "
    "source before you post it.",
    "source_figure_missing": "The source names {count} pictures that are not in the upload or "
    "that this tool cannot read, so each figure shows no picture: add them and upload again, or "
    "describe each figure yourself.",
    # One sentence for a LaTeX and a Word source: nothing compiles or prints either in a job yet.
    "source_not_compared": "This file was converted from the source itself and was not compared "
    "with its printed pages: read the converted file against your own copy before you post it.",
    "page_turned": "This page was saved sideways in the PDF, so it was turned upright to be read.",
    "actualtext_ignored": "The PDF holds other words for some of this page than the ones "
    "printed on it. The printed words were used. Compare the page with the original.",
    # Word and PowerPoint uploads (`web.office_census`); "{count}" is the number counted.
    "office_tracked_changes": "Tracked changes (insertions and deletions) that nobody "
    "accepted or rejected in this Word file: {count}. The PDF this was read from may show "
    "words that were deleted and not yet the final text. Accept or reject them in Word, then "
    "upload the file again, before you give this to students.",
    "office_speaker_notes": "Slides with speaker notes: {count}. The notes are not in this "
    "file: only the slides were read.",
    "office_hidden_slides": "Hidden slides: {count}. They are not in this file.",
    "office_comments": "Comments in the original file: {count}. They are not in this file.",
    # A Word file read from the file itself (`source.docx_reader`); "{count}" as above.
    "word_hidden_text": "Hidden text in the Word file: {count} runs of words. They are left "
    "out of this file, as Word leaves them out of the page.",
    "word_text_boxes": "Text boxes in the Word file: {count}. Look at whether their words are in "
    "this file where they belong.",
    "word_headers_footers": "Running headers and footers in the Word file: {count}. They are "
    "not in this file.",
    "word_objects": "Diagrams, charts or embedded objects in the Word file: {count}. They "
    "are not in this file, so describe them or add them again as pictures.",
    "word_table_flattened": "Tables in the Word file that are too large to keep as a table: "
    "{count}. Each is written as a list, one item for each row, so a student does not get its "
    "columns. Look at them, or split the table in Word and upload the file again.",
    "word_rtl_text": "Right-to-left paragraphs in the Word file: {count}. Their words are in "
    "reading order, but this file shows them left to right.",
    "word_tracked_changes": "Tracked changes (insertions and deletions) that nobody accepted "
    "or rejected in this Word file: {count}. This file has the text as if all were accepted. "
    "Accept or reject them in Word, then upload the file again, before you give this to "
    "students.",
}

# What the job page says of what it found and converted (`core.page_checks.HANDLED_CODES`):
# the thing named singular and plural, then what was done with it, for any count.
HANDLED_MESSAGES: dict[str, tuple[str, str, str]] = {
    "footnote": (
        "footnote",
        "footnotes",
        "kept where they fall in the text; a mark in the text links to its footnote where the "
        "mark could be found.",
    ),
    "code_block": (
        "block of program code",
        "blocks of program code",
        "kept as code, with line breaks and indentation, without highlighting.",
    ),
    "page_turned": (
        "page",
        "pages",
        "saved sideways in the PDF and turned upright to be read.",
    ),
}

UNKNOWN_CHECK_MESSAGE = "A check did not pass, so compare the proposal with the original closely."
# A table check with no sentence of its own is still named by the part of the table it is about,
# so the reviewer is told where to look (rows, headers, words, maths), not only that one failed.
UNKNOWN_TABLE_CHECK_MESSAGE = (
    "A check on the {part} of this table did not pass, so compare them with the image."
)
TABLE_CHECK_PARTS = {
    "table.grid": "rows and columns",
    "table.grid_agreement": "rows and columns",
    "table.headers": "header cells",
    "table.row_headers": "row headers",
    "table.cell_text": "words and numbers",
    "table.edge_text": "words and numbers",
    "table.math": "math cells",
    "table.math_symbols": "math cells",
    "table.math_signs": "math cells",
    "table.math_style": "math cells",
}
UNKNOWN_REASON_MESSAGE = "This item could not be converted, so the original is kept."
UNKNOWN_NOTICE_MESSAGE = "Something in this file may need a look."

# What each kind of decision is called, for the review screen's headings and for the role a
# screen reader says in Listen (`web.listen`): one table, so the two never say it two ways.
KIND_LABELS = {
    Kind.EQUATION: "Equation",
    Kind.FIGURE: "Figure",
    Kind.TABLE: "Table",
    Kind.HEADING: "Heading",
    Kind.PARAGRAPH: "Paragraph",
    Kind.LIST_ITEM: "List item",
}

# The other roles Listen names, in plain words: not the ARIA terms ("Complementary
# landmark", "Content information landmark") a person who has never met them would not know.
LISTEN_LABELS = {
    "main": "Main content",
    "navigation": "Navigation",
    "complementary": "Side notes",
    "contentinfo": "Footer",
    "banner": "Header",
    "region": "Section",
    "search": "Search",
    "list": "List",
    "page-title": "Page title",
    "page-language": "Page language",
    "language-change": "Language change",
    "caption": "Caption",
    "image": "Image",
    "image-not-converted": "Image, not converted",
    "not-converted": "Not converted",
    "note": "Note",
    "term": "Term",
    "definition": "Definition",
    "code": "Code",
    "quote": "Quote",
    "end-quote": "End quote",
    "page-break": "Page break",
    "section-closed": "Collapsed section",
    "expandable": "Expandable section",
    "row": "Row",
    "section": "Section",
    "long-description": "Long description",
    "skip-link": "Skip link",
}

SEVERITY_LABELS = {"error": "Must be fixed", "warning": strings.WORTH_A_LOOK}
# Failed checks of a fix accepted with optional notes (`Fix.review == "optional"`): they
# never block anything, so they are labelled as notes, not by severity.
NOTE_LABEL = "Note"

# Confidence words. "High" starts at the default auto-accept bar
# (Settings.auto_accept_confidence), so a "High" item in review was held back by a check,
# not by the model's own doubt.
CONFIDENCE_WORDS = ((85, "High"), (60, "Medium"), (0, "Low"))


@dataclass(frozen=True)
class Explained:
    """A sentence for the reviewer plus the raw code it explains."""

    text: str
    code: str  # e.g. "latex.allowed_commands: unknown_command", for the secondary line
    known: bool  # False when the code has no message of its own (neutral fallback)
    counted: bool = False  # the sentence already holds the notice's count (a notice's "{count}")


def _drawn_wording(text: str) -> str:
    """`text` for a formula the PDF draws as outlines: its characters are drawn, not stored."""
    return text.replace("the text stored in the PDF", "the characters drawn in the PDF").replace(
        "the PDF stores at", "the PDF draws at"
    )


# The same decision when the model gave a reading: its own copy of the picture (for a table, its
# rows as it gave them), which nobody has corrected. It is in no file a student gets until the
# reviewer decides with "Save and accept".
PICTURE_TEXT_PROPOSED = (
    "This picture holds writing, a table or values printed on it, and the model's copy of it "
    "could not be relied on. The long description box below holds the model's reading as it gave "
    "it (for a table, its rows), uncorrected, and a part of the picture may be missing from it: "
    "compare it with the picture and correct it, then choose \u201cSave and accept\u201d. "
    "\u201cSave, decide later\u201d keeps the figure waiting. Until you accept, it is in no file "
    "a student gets, and the figure has only its alt text."
)


def explain_check(check: Check, *, fix: Fix | None = None) -> Explained:
    """The sentence for a failed check. `fix`: the fix the check is on, where there is one. A
    figure's `picture_writing_lost` reads by what its long description box holds: the model's
    uncorrected reading (a lost table's rows follow its description there,
    `figure_step._lost_answer`), or nothing, when nothing was copied and the message says to write
    it. Every card that names the check passes its fix, so they all say the same."""
    code = f"{check.name}: {check.code}" if check.code else check.name
    text = CHECK_MESSAGES.get((check.name, check.code or ""))
    text_proposed = fix is not None and fix.figure is not None and bool(fix.figure.long_description)
    if text_proposed and (check.name, check.code) == (
        "figure.transcription",
        "picture_writing_lost",
    ):
        text = PICTURE_TEXT_PROPOSED
    if text is not None:
        if check.drawn:
            text = _drawn_wording(text)
        return Explained(text, code, known=True)
    if check.name.startswith(AXE_RULE_PREFIX) and check.code:
        return Explained(AXE_RULE_MESSAGE.format(rule=check.code), code, known=True)
    if check.name.startswith("table."):
        part = TABLE_CHECK_PARTS.get(check.name, "contents")
        return Explained(UNKNOWN_TABLE_CHECK_MESSAGE.format(part=part), code, known=False)
    return Explained(UNKNOWN_CHECK_MESSAGE, code, known=False)


def source_item_notes(result: DocumentResult) -> dict[str, str]:
    """For a source job, a sentence per item that names what LaTeX reported about it (from
    `DocumentResult.source_report`): the picture a figure asked for, the commands a formula
    uses that are not defined. Element id -> sentence; empty for a PDF."""
    report = result.source_report
    if report is None:
        return {}
    notes: dict[str, str] = {}
    for figure in report.figures:
        notes[figure.element_id] = (
            f"The picture “{figure.name}” named at this figure is not in the upload, or is a "
            "kind this tool does not read (PNG, JPEG, GIF and PDF are read). Add it and upload "
            "again, or describe the figure yourself."
        )
    commands: dict[str, list[str]] = {}
    for mark in report.marks:
        if mark.in_formula and mark.element_id and mark.name:
            names = commands.setdefault(mark.element_id, [])
            if mark.name not in names:
                names.append(mark.name)
    kinds = {e.id: e.kind.value for e in result.elements}
    holders = {"table": "this table", "heading": "this heading", "figure": "this caption"}
    for element_id, names in commands.items():
        listed = ", ".join(names[:5])
        verb = "is" if len(names) == 1 else "are"
        where = holders.get(kinds.get(element_id, ""))
        subject = f"A formula in {where}" if where else "This formula"
        sentence = (
            f"{subject} uses {listed}, which {verb} not defined. It is shown as it was written."
        )
        before = notes.get(element_id)
        notes[element_id] = f"{before} {sentence}" if before else sentence
    return notes


# The two reasons that point to the scan option: what reading such pages uses is added to them
# (`outcome.image_pages_cost_offered`), as everywhere else the option is offered.
SCAN_OPTION_REASONS = ("handwritten_page", "scanned_page")


def explain_reason(reason: str, *, scan_cost: str = "") -> Explained:
    """The sentence for a stored reason. `scan_cost`: what reading scanned or handwritten
    pages uses, added to the reasons that tell the person to ask for them to be read."""
    text = REASON_MESSAGES.get(reason)
    if text is not None and scan_cost and reason in SCAN_OPTION_REASONS:
        text = f"{text} {scan_cost}"
    return Explained(text or UNKNOWN_REASON_MESSAGE, reason, known=text is not None)


# The same two codes for a page the page reader converted (`pipeline.notices.from_medium`: no
# figure stands for it, so its notice has no element): it was read, not kept as a picture.
CONVERTED_NOTICE_MESSAGES: dict[str, str] = {
    "handwritten_page": "Handwritten, read from a picture of the page and converted to text: "
    "small errors are possible, so compare it with the original.",
    "handwriting_on_page": "Handwriting on a typed page, read from a picture of it and "
    "converted to text: small errors are possible, so compare it with the original.",
}


def explain_notice(notice: Notice) -> Explained:
    """The sentence for a notice, with its "{count}" filled: every screen that prints a notice
    goes through here, so none shows the placeholder."""
    converted = notice.element_id is None and notice.code in CONVERTED_NOTICE_MESSAGES
    text = (CONVERTED_NOTICE_MESSAGES if converted else NOTICE_MESSAGES).get(notice.code)
    counted = text is not None and "{count}" in text
    if text is not None and counted:
        text = text.replace("{count}", f"{notice.count:,}")
    return Explained(
        text or UNKNOWN_NOTICE_MESSAGE, notice.code, known=text is not None, counted=counted
    )


def severity_label(check: Check) -> str:
    return SEVERITY_LABELS.get(check.severity, check.severity)


def confidence_percent(confidence: float) -> int:
    """Whole percent, rounded half up. The review screen shows this number and the bulk
    threshold compares against it, so "80%" on screen always means "at or above 80%"."""
    return math.floor(confidence * 100 + 0.5)


def confidence_word(confidence: float) -> str:
    percent = confidence_percent(confidence)
    return next(word for floor, word in CONFIDENCE_WORDS if percent >= floor)


def confidence_label(confidence: float | None) -> str:
    """'Low (45%)'. A word first, so the number is not the only cue."""
    if confidence is None:
        return "Not given"
    return f"{confidence_word(confidence)} ({confidence_percent(confidence)}%)"
