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
their own table, `NOTICE_MESSAGES`, one entry per code in `core.page_checks.TABLE`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from readablestem.core.types import Check, DocumentResult, Fix, Notice
from readablestem.pipeline.listening import KIND_LABELS as KIND_LABELS
from readablestem.pipeline.validate import ALT_MAX_CHARS, MAX_LATEX_CHARS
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
    ("latex.no_control_characters", "control_character"): "The LaTeX holds an invisible "
    "control character, usually where a backslash was lost: retype the LaTeX.",
    ("latex.length", "too_long"): f"The LaTeX is longer than {MAX_LATEX_CHARS:,} characters, "
    "which usually means more than one equation was transcribed.",
    ("latex.balanced_braces", "unbalanced_braces"): "A { or } has no partner in the LaTeX.",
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
    (
        "equation.text_layer",
        "text_layer_mismatch",
    ): "Many symbols differ from the text stored in the PDF. Compare them one by one.",
    (
        "equation.text_layer",
        "symbol_mismatch",
    ): "A letter, digit or Greek letter differs from the text stored in the PDF.",
    ("equation.box_ends", "box_ends"): (
        "The PDF has characters at the start or end of this equation that the student page does "
        "not. They may belong to the text beside it. Check that nothing is missing at either "
        "end."
    ),
    ("equation.text_layer_numbers", "number_mismatch"): (
        "A number differs from the text stored in the PDF. The digits are the same but in "
        "another order or place, such as 36 for 63 or 9.81 for 98.1."
    ),
    ("equation.text_layer_case", "case_mismatch"): (
        "A capital letter is small here, or a small letter is a capital, compared with the text "
        "stored in the PDF."
    ),
    ("equation.text_layer_signs", "sign_mismatch"): (
        "A sign or arrow differs from the PDF. Look at the minus signs, ±, =, <, ≤, ≈ and arrows."
    ),
    (
        "equation.text_layer_accents",
        "accent_mismatch",
    ): "A mark over a letter, such as a hat or a tilde, differs from the PDF.",
    (
        "equation.drawn_marks",
        "mark_mismatch",
    ): "A bracket, comma, dot or prime differs from the PDF.",
    (
        "equation.text_layer_species",
        "species_mismatch",
    ): "A chemical formula, charge, state or arrow differs from the PDF. Compare each formula.",
    ("equation.text_layer_style", "style_mismatch"): (
        "A letter style that carries meaning differs from the PDF, such as a bold vector shown "
        "plain."
    ),
    (
        "equation.text_layer_style",
        "course_notation_mismatch",
    ): "Your course notation writes this letter in bold, but it was read as plain.",
    (
        "equation.glyph_style",
        "glyph_style_mismatch",
    ): "A letter's style differs from the PDF, such as upright for italic or bold for plain.",
    (
        "equation.text_layer_style",
        "style_cosmetic",
    ): "A letter's style differs from the PDF, but not in a way that changes the meaning.",
    (
        "equation.page_reading",
        "page_reading_mismatch",
    ): "The tool read this equation twice and got two answers. Compare it symbol by symbol.",
    ("equation.page_reading", "reader_crop_mismatch"): (
        "The tool read this equation twice and got two answers. Compare both with your PDF and "
        "pick the right one."
    ),
    (
        "equation.flag_policy",
        "flag_policy",
    ): "No check found a problem, but equations like this are misread more often than others.",
    ("equation.no_text_layer", "no_text_layer"): (
        "This equation is a picture in the PDF, so there was no text to check the reading "
        "against. Compare it symbol by symbol."
    ),
    # The reading was not compared with the PDF's own text, and why (`equation_step.not_compared`).
    ("equation.not_compared", "no_characters"): (
        "The PDF stores no text for this equation, so the reading could not be checked against "
        "it. Compare it symbol by symbol."
    ),
    ("equation.not_compared", "unmapped_characters"): (
        "The PDF's font does not say which characters these are, so the reading could not be "
        "checked against it. Compare it symbol by symbol."
    ),
    ("equation.not_compared", "no_usable_characters"): (
        "The PDF stores only signs and punctuation for this equation, so the reading could not "
        "be checked against it. Compare it symbol by symbol."
    ),
    ("equation.not_compared", "bold_letter"): (
        "This bold letter comes from the PDF's own text. The picture was not read as well, so "
        "there was nothing to compare it with."
    ),
    # A page converted from an image (pipeline.image_page, ADR 0007)
    ("image_page.no_text_layer", "image_page"): (
        "This was read from a picture of the page, so there was no text to check it against. "
        "Compare it with your PDF."
    ),
    ("image_page.read_confidence", "read_medium"): (
        "The tool was not sure of every word or symbol here and used the context to settle some."
    ),
    (
        "image_page.read_confidence",
        "read_low",
    ): "Part of this was hard to read. Compare it with your PDF and correct what is wrong.",
    ("image_page.maths_always_checked", "maths_checked"): (
        "This was read from a picture and has math in it, so you are always asked to check it. "
        "Compare each formula symbol by symbol."
    ),
    ("image_page.illegible", "illegible"): (
        "Some of this could not be read and is marked [illegible]. Look at your PDF and write "
        "what it says."
    ),
    ("image_page.inline_math", "inline_math_invalid"): (
        "A formula in this text could not be converted, so its LaTeX is shown in square "
        "brackets. Correct it from your PDF."
    ),
    ("image_page.single_reading", "single_reading_no_box"): (
        "This equation was read once, with the whole page, and not again from a close-up. "
        "Compare it symbol by symbol."
    ),
    ("equation.reader_reading", "reader_reading"): (
        "This equation was read once, with the whole page, and not again from a close-up. "
        "Compare it symbol by symbol."
    ),
    ("image_page.single_reading", "single_reading_reader"): (
        "This equation was read once, with the whole page, and not again from a close-up. "
        "Compare it symbol by symbol."
    ),
    ("image_page.single_reading", "single_reading_crop_failed"): (
        "This equation was read once, with the whole page. A close-up of it could not be read. "
        "Compare it symbol by symbol."
    ),
    ("image_page.omitted_region", "omitted_region"): (
        "There is writing here that the student page seems to leave out. Write what it says, or "
        "keep it as an image."
    ),
    ("page_reader.doubt", "reader_doubt"): (
        "The tool was unsure of something here. It is listed below with the other way it may read."
    ),
    ("page.second_look", "second_look"): (
        "The tool compared the finished page with your PDF a second time and found something to "
        "check here. If your PDF agrees with it, correct this item."
    ),
    ("page_reader.omitted_words", "words_omitted"): (
        "Some words on this page may be missing. This is about the whole page, not only this "
        "item: compare the page with your PDF and add what is missing."
    ),
    ("page_reader.not_enough", "description_not_enough"): (
        "Words may not be enough for what this picture is for. Add what is missing, or ask for "
        "a tactile or data version."
    ),
    ("image_page.case_check", "case_mismatch"): (
        "A letter here is taller or shorter than the capital or small letter it was read as. "
        "Compare the case of each letter."
    ),
    ("image_page.script_check", "script_lost"): (
        "There is a small raised or lowered mark that the student page shows at full size or "
        "leaves out. Look for a missing power or subscript."
    ),
    ("image_page.script_check", "script_added"): (
        "The student page has a power or subscript on a symbol that is written at full size on "
        "the line."
    ),
    ("image_page.script_check", "script_moved"): (
        "A power may be shown as a subscript here, or the reverse. Look at which way each small "
        "mark sits."
    ),
    ("table.no_text_layer", "no_text_layer"): (
        "This table was read from a picture of the page, so there was no text to check its "
        "cells against. Compare every value."
    ),
    ("equation.region", "half_fraction"): (
        "The equation was cut at a fraction bar, so the top or the bottom may be missing. "
        "Compare it with the page."
    ),
    (
        "equation.pdf_correction",
        "glyph_reconciled",
    ): "One symbol was corrected from the PDF's own text, which names it exactly.",
    (
        "equation.pdf_correction",
        "unit_dropped",
    ): "A unit that the PDF sets outside the formula was taken out of it.",
    (
        "equation.pdf_correction",
        "slash_kept",
    ): "The PDF prints a slash here, so it is written as a slash and not as a fraction.",
    ("equation.pdf_correction", "number_dropped"): (
        "The equation number printed beside this formula was kept as its number, not as part of "
        "the math."
    ),
    # Only results made before the main model read every equation first carry this note.
    ("equation.single_reading", "single_reading"): "In this older result the smaller model "
    "read this equation once, and its answer passed every check, so it was accepted as it "
    "stood. Newer conversions have the main model read every equation.",
    ("equation.fallback_reading", "fallback_answer"): (
        "The main model could not answer, so another model read this equation. Its answer "
        "passed every check."
    ),
    ("equation.fallback_reading", "fallback_not_reread"): (
        "The main model could not answer, so another model read this equation once. Compare it "
        "symbol by symbol."
    ),
    (
        "equation.not_equation",
        "not_equation_unconfirmed",
    ): "The tool thinks this is not an equation but could not confirm it.",
    # Alt text (pipeline.validate.check_alt)
    ("alt.decorative", "decorative_with_text"): "A decorative figure must have empty alt "
    "text, so clear the text or uncheck Decorative.",
    ("alt.not_empty", "empty"): "The alt text is empty: describe the figure, or mark it as "
    "decorative.",
    ("alt.length", "too_long"): f"The alt text is long: keep it to {ALT_MAX_CHARS} "
    "characters or fewer.",
    ("alt.no_redundant_prefix", "redundant_prefix"): (
        "The alt text starts with words like “image of”, which screen readers already say. "
        "Start with what it shows."
    ),
    (
        "alt.not_filename",
        "filename",
    ): "The alt text looks like a file name. Describe what the figure shows instead.",
    ("alt.no_bidi_controls", "bidi_control"): "The alt text contains invisible characters that "
    "reverse the reading direction, so retype it without them.",
    ("alt.no_url_or_markup", "url_or_markup"): (
        "The alt text has a web address, HTML or a LaTeX command in it. Use plain words instead."
    ),
    ("alt.not_placeholder", "placeholder"): 'The alt text is a placeholder (like "image" or '
    '"Figure 2") and says nothing about the figure.',
    ("alt.not_caption_copy", "caption_copy"): (
        "The alt text repeats the caption, which is read out anyway. Say what the figure shows "
        "instead."
    ),
    # Figures (pipeline.figure_step)
    ("figure.decorative_consistency", "decorative_conflict"): (
        "This figure was marked decorative but may carry information. Look at it before hiding "
        "it from screen readers."
    ),
    # Decoration with evidence only (pipeline.decoration, WS6.4)
    ("figure.decoration", "decoration_unproven"): (
        "This figure may be decoration, but nothing in the PDF confirms it. Describe it, or "
        "mark it as decorative."
    ),
    ("figure.decoration", "decoration_by_rule"): (
        "This figure looks like decoration, from its shape or because it repeats, so screen "
        "readers skip it."
    ),
    # Tables (pipeline.table_step)
    ("table.grid", "grid_invalid"): "Cells overlap or leave gaps. Compare the rows and columns.",
    (
        "table.headers",
        "header_problem",
    ): "The header cells look wrong. Check which cells are headers.",
    ("table.headers", "no_headers"): "No cell is marked as a header, so screen readers cannot "
    "say what each value means: mark the header row or column.",
    ("table.headers", "none_printed"): (
        "The page shows no headers for this table, so none are marked. If a row or a column "
        "does name the others, mark it."
    ),
    ("table.grid_agreement", "grid_size_differs"): (
        "The PDF's own layout has a different number of rows or columns. Look for one that is "
        "missing, split or merged."
    ),
    (
        "table.grid_agreement",
        "spans_differ",
    ): "The PDF's own layout merges different cells. Look at the merged cells.",
    (
        "table.cell_text",
        "text_mismatch",
    ): "A word or number differs from the text stored in the PDF.",
    ("table.cell_text", "cell_mismatch"): (
        "Every word and number is in the right row, but one is in a different column than in "
        "the PDF."
    ),
    (
        "table.cell_text",
        "row_mismatch",
    ): "Every word and number is there, but one is in a different row than in the PDF.",
    ("table.cell_text", "whitespace_differs"): "The cells match the text stored in the PDF "
    "once spacing is ignored, so this was accepted as it is.",
    ("table.cell_text", "no_pdf_text"): (
        "The PDF stores no text for this table, so its cells could not be checked. Compare "
        "every value."
    ),
    ("table.edge_text", "text_at_edge"): (
        "There is text right under this table, lined up with a column. It may be the rest of "
        "the last row."
    ),
    (
        "table.math",
        "invalid_latex",
    ): "The math in a cell could not be converted, so that cell shows plain text.",
    ("table.math", "flattened_maths"): (
        "Some cells hold math that the PDF's text does not store fully, such as a fraction or a "
        "vector arrow. Write those cells as LaTeX, or keep the image."
    ),
    ("table.math_symbols", "symbol_mismatch"): (
        "A letter, digit or Greek letter in a math cell differs from the text stored in the PDF."
    ),
    (
        "table.math_signs",
        "sign_mismatch",
    ): "A sign in a math cell differs from the PDF. Look at the minus signs, ± and =.",
    ("table.math_style", "style_mismatch"): (
        "A letter style that carries meaning differs from the PDF in a math cell, such as a "
        "bold vector shown plain."
    ),
    ("table.math_style", "style_cosmetic"): (
        "A letter's style in a math cell differs from the PDF, but not in a way that changes "
        "the meaning."
    ),
    ("table.cell_reading", "differs_from_table_reading"): (
        "This formula is also a cell of a table, and the two were read differently. Keep the "
        "one that is right."
    ),
    ("table.row_headers", "row_headers_dropped"): (
        "The column of row labels could not be used as headers, because it comes after data "
        "cells. Check that each value can still be found by its row."
    ),
    # The grid has the header rows the PDF's layout shows, or none (`table_step.layout_headers`):
    # the sentence names no header, and `no_headers` asks for the choice when there is none.
    ("table.source", "local_grid"): (
        "The tool could not read this table, so its rows and columns come from the PDF's own text."
    ),
    ("image_page.fallback_reading", "fallback_not_reread"): (
        "The main model could not read this scanned page, so another model read it once. "
        "Compare it with your PDF."
    ),
    ("table.fallback_reading", "fallback_not_reread"): (
        "The main model could not read this table, so another model read it once. Compare every "
        "cell."
    ),
    ("table.kind", "written_as_text"): (
        "This did not look like a table of data, so students get its text in reading order. If "
        "it is a table, use the rows and columns from the PDF."
    ),
    ("table.kind", "numbers_not_a_table"): (
        "This did not look like a table of data, but its cells hold numbers, so its rows and "
        "columns come from the PDF's own text."
    ),
    # Long descriptions and chart data tables (pipeline.figure_step)
    ("figure.data_values", "values_from_image"): (
        "The data table was read from the picture, so its values may be off. Its caption tells "
        "students they are approximate."
    ),
    ("figure.values_checked", "values_printed_unchecked"): (
        "The values seem to be printed on this chart, but the PDF's own text could not confirm "
        "them. Compare the data table with the picture."
    ),
    ("figure.values_checked", "values_not_in_text"): (
        "The PDF's own text has other numbers here, so the caption says the values are "
        "approximate. Compare the table with the picture, and remove it if it is wrong."
    ),
    ("figure.fallback_reading", "fallback_answer"): (
        "The main model could not answer, so another model described this figure. Its answer "
        "passed every check."
    ),
    ("figure.fallback_reading", "fallback_not_reread"): (
        "The main model could not answer, so another model described this figure. Compare it "
        "with the picture."
    ),
    ("figure.transcription", "picture_writing_lost"): (
        "This picture has writing, a table or values on it that could not be copied out. Write "
        "what it says in the longer description."
    ),
    (
        "figure.long_description",
        "long_description_unsure",
    ): "Part of this picture was hard to read, so the description may be wrong in places.",
    ("figure.source_alt", "source_alt_unchecked"): (
        "This alt text comes from the PDF itself. The tool could not write a description of its "
        "own."
    ),
    # Headings (pipeline.heading_step)
    ("heading.text", "heading.empty_text"): "This heading has no text, so it cannot be used "
    "as a heading.",
    ("heading.outline", "heading.level_repaired"): (
        "The level was changed so that the headings do not skip a level. Check that it fits the "
        "sections around it."
    ),
    ("heading.evidence", "heading.weak_evidence"): (
        "This line is bold but no larger than the text, and it has no section number. It may be "
        "a label in the text."
    ),
    (
        "heading.all_caps",
        "heading.all_caps",
    ): "The text is all capitals, which is often a label or a running header.",
    (
        "heading.length",
        "heading.very_short",
    ): "The text is very short, which is often a label such as “Ex.”.",
    (
        "heading.sentence",
        "heading.sentence_like",
    ): "It reads like a sentence or a lead-in, not a title.",
    (
        "heading.numbered",
        "heading.numbered_unconfirmed",
    ): "It is a numbered line, but the numbers around it do not look like a run of sections.",
    (
        "heading.list_like",
        "heading.list_like",
    ): "It starts like a numbered list item, so it may be part of a list.",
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
    "cells, so screen readers cannot say what its values mean. Mark a header on the table's card, "
    "unless the page prints none.",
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
    "low_confidence": "The tool was not sure enough to write this. Write it yourself, or keep "
    "the original.",
    # (A box the main model judged is no equation goes back to the PDF's words, or to a
    # figure, with nobody asked; this is what is left: a table's cell, a mark inside a line
    # with no characters, a cheap model's verdict the main model could not confirm.)
    "not_equation": "The model judged that this is not an equation: if it is, type the LaTeX, "
    f"and if not, choose “{strings.KEEP_AS_IMAGE}”.",
    # An equation read from a PDF, and a formula of a LaTeX or Word source that could not be
    # converted and has no proposal of ours (`source.ltx_reader.equation_fix`): the same words
    # are true of both, so they name neither the model nor the image.
    "invalid_latex": "What was read for this equation failed a check, so it is not used. Type "
    "the LaTeX, or keep the original.",
    "invalid_alt": "The alt text written for this figure failed a check, so it is not used. Write "
    f"the alt text, or choose “{strings.KEEP_WITHOUT_DESCRIPTION}”.",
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
    "from the next, choose Looks right; if not, split it into one part per option, or change "
    "the words.",
    "text.not_on_page": "Words of this part are not in the page students are given. Read it "
    "against the original, and put the words back if students need them.",
    "text.lines_missing": "The reading of this page left these lines out. They were put back from "
    "the PDF's own text, where the PDF has them. Compare them with the original: if students need "
    "them, choose Looks right; if not, leave them out.",
    # Table step (pipeline.table_step)
    "table_not_rebuilt": "The tool could not rebuild this table, so the student page has a "
    "picture of it. Screen readers cannot read the cells of a picture.",
    "not_data_table": "This looks like text set out in boxes, not a table of data, so the "
    "student page has a picture of it. Screen readers cannot read a picture.",
    "invalid_table": "The tool's reading of this table could not be used, so the student page "
    "has a picture of it. Screen readers cannot read the cells of a picture.",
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
    "budget_cancelled": "The conversion was stopped before this item was converted.",
    "budget_unknown": "A spending limit was reached before this item was converted.",
    # Pages and handwriting kept as images before any model work (pipeline.page_type).
    # Final wording for the beta (handwriting design, section 3.3).
    # Where such pages are read when asked for, `explain_reason` adds how to ask.
    "handwritten_page": "This page is handwritten and was not converted, so it is kept as an "
    "image, marked “Not converted”.",
    "scanned_page": "This page is a scanned image and was not converted, so it is kept as an "
    "image, marked “Not converted”.",
    "unread_page": "Nothing on this page could be read as text, so the page is kept as an "
    "image, marked “Not converted”.",
    "page_read_failed": "This page could not be read, so it is kept as an image, marked "
    "“Not converted”. The rest of the document was read.",
    "page_not_rendered": "This page could not be shown, so nothing was read from it and the "
    "file says so, marked “Not converted”. The rest of the document was read.",
    "reader_service_failed": "The model service did not answer for this page, so it is not "
    "converted yet. The file has a picture of it, after any words stored in the PDF.",
    "reader_limit_reached": "A spending limit was reached before this page could be read, so it "
    "is not converted yet. The file has a picture of it, after any words stored in the PDF.",
    "reader_answer_unusable": "The model gave no answer that could be used for this page, so it "
    "is not converted yet. The file has a picture of it, after any words stored in the PDF.",
    "handwriting_on_page": "This is handwriting on a typed page and was not converted, so "
    "it is kept as an image after the typed text.",
}

# DocumentResult.notices: one sentence per notice code for the job page's list ("Not
# handled in this file" and "Worth a look"; core.types.Notice). Kept apart from the
# check and fix-reason tables because a notice is not a review decision. Every code in
# core.page_checks.TABLE has an entry (tests/test_web_review_messages.py).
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
    "reader_service_failed": "Not converted yet, because the model service did not answer: the "
    "page is kept as an image, after any words stored in the PDF.",
    "reader_limit_reached": "Not converted yet, because a spending limit was reached: the page is "
    "kept as an image, after any words stored in the PDF.",
    "reader_answer_unusable": "Not converted yet, because the model gave no answer that could be "
    "used: the page is kept as an image, after any words stored in the PDF.",
    "handwriting_on_page": "Handwriting on a typed page: the typed text was converted, and "
    "the handwriting is kept as an image after it.",
    "ocr_text_layer_ignored": "Hidden text that a tablet or a text recognition (OCR) program "
    "guessed from the page ({count} characters) was not used.",
    "drawings_not_analysed": (
        "The drawings on this page were not analyzed, so handwriting on it may be missing. "
        "Compare the page with your PDF."
    ),
    "tables_not_searched": (
        "The search for tables did not finish on this page, so a table may read as plain text. "
        "Compare the page with your PDF."
    ),
    "hidden_text_ignored": (
        "Some text in the PDF ({count} characters) cannot be seen when the page is shown or "
        "printed, so it was left out. If students need it, add it to your source file and "
        "upload that again."
    ),
    "hidden_text_check": (
        "This page has a lot of text ({count} characters) that cannot be seen when it is shown "
        "or printed, so it was left out. It may be words the page needs. If students need it, "
        "add it to your source file and upload that again."
    ),
    "file_cut_off": "This file looks cut off: its last pages are empty, so the rest is not in "
    "the converted file. Upload a fresh copy, or continue with the pages before them.",
    "file_repaired": (
        "This PDF was damaged and had to be repaired to open it. A page that is empty may have "
        "lost its content, so compare the pages with your PDF."
    ),
    "structure_ignored": (
        "This PDF's tags were not used, so any picture descriptions stored in them are not "
        "carried over."
    ),
    "code_block": "Program code keeps its line breaks and indentation, without highlighting.",
    "footnote": (
        "A footnote stays where it falls in the text, and its mark links to it where the mark "
        "could be found."
    ),
    "colour_used": (
        "Passages printed in color: {count}. The student page does not keep color. If a color "
        "means something, such as answers in red, say it in words."
    ),
    "table_header_missing": (
        "This table goes on from the page before, but it could not be given that table's "
        "headers. Set its header row."
    ),
    "table_header_carried": (
        "This table goes on from the page before, so it has that table's header row. If it is a "
        "different table, set its own."
    ),
    "colour_only": (
        "A figure tells things apart by color alone. Say in its description what each color means."
    ),
    "scripts_flattened": (
        "Raised or lowered text here, such as an exponent or a charge, is written on the line. "
        "Check that it reads right."
    ),
    "layer_words_noted": (
        "Pages where the reading and the PDF's own text differ in a word, number or sign: "
        "{count}. Missing words were put back. Each place is listed on its page, for you only."
    ),
    "reader_noted": "Notes for you on this page: {count}. Students do not see them.",
    "reader_noted_exam": (
        "This looks like an exam or quiz but was not converted as one, so a figure description "
        "may give an answer away. If students will be tested with it, change the exam or quiz "
        "choice."
    ),
    "signs_misnamed": "Formulas set in a font that gives some of its signs the wrong name (an "
    "equals sign stored as “¼”, for example): {count}. Those signs were read from the picture and "
    "could not be compared with the PDF's own text.",
    "struck_text": (
        "Text struck through on the page is kept and read out as deleted. If students do not "
        "need it, take it out."
    ),
    "struck_not_kept": (
        "Something in this table or equation is struck through on the page but reads as "
        "ordinary text here. Take out what students do not need."
    ),
    "form_fields": (
        "This PDF is a fillable form. Its fields are written out as text and cannot be filled "
        "in here, so keep the PDF for students who need to fill it in."
    ),
    "annotations_read": (
        "All {count} comments in the PDF are on the student page, each starting “Note on the "
        "page:”. Read them before you post it, and leave out any that are not for students."
    ),
    "attachments_not_converted": (
        "Files attached to this PDF ({count}) are not converted. Give them to students yourself "
        "if they need them."
    ),
    "option_labels": (
        "Answer options (A, B, C) run together here, so a screen reader reads them as one "
        "block. Split them if students need to tell them apart."
    ),
    "rtl_text": (
        "This text is written right to left. The PDF may store its words in another order, so "
        "check that they read in the right order."
    ),
    "text_not_on_page": (
        "Some words of this part of the page are not on the student page. Put them back if "
        "students need them."
    ),
    "lines_missing": (
        "The reading of this page left out lines of the PDF's own text. They were put back "
        "where the PDF has them. Leave out what students do not need."
    ),
    "link_scheme_dropped": "A link in the PDF was not kept: it is not a web or email address.",
    "link_text_unclear": "This link's text does not say where it goes (for example, “click here”).",
    "lang_detected": "The language was detected from the text. Check that it is right.",
    "lang_assumed": (
        "The PDF does not say which language it is in, so English is assumed. Confirm it before "
        "you post: screen readers read the whole page in that voice."
    ),
    "lang_mixed": (
        "This document has more than one main language. The one with the most text is used, and "
        "passages in others are marked. Confirm it before you post: screen readers read the "
        "page in that voice."
    ),
    "long_description_missing": "A complex figure, such as a chart or a diagram, has no "
    "long description yet.",
    "picture_writing_not_transcribed": (
        "This picture has writing on it that is described but not written out. If students need "
        "the exact words, add them to the longer description."
    ),
    "image_page_converted": (
        "This page was read from a picture, so there was no text to check it against. Compare "
        "it with your PDF."
    ),
    "page_order_stopped": (
        "The reading order of this page was not checked by the model, because the budget for "
        "this document ran out. Check that columns, notes and headers read in the right order."
    ),
    "page_order_unchecked": (
        "The reading order of this page could not be checked by the model. Check that columns, "
        "notes and headers read in the right order."
    ),
    "page_reader_stopped": (
        "The budget for this document ran out before this page was read, so it has the text and "
        "layout found in the PDF. Compare it with your PDF."
    ),
    "page_reader_unread": (
        "The model could not read this page, so it has the text and layout found in the PDF. "
        "Compare it with your PDF."
    ),
    "second_look_missing": (
        "This page was not compared with your PDF a second time, as the other pages were. "
        "Compare it yourself."
    ),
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
    "word_table_flattened": "Tables in the file that are too large to keep as a table: "
    "{count}. Each is written as a list, one item for each row, so a student does not get its "
    "columns. Look at them, or split the table in Word and upload the file again.",
    "word_rtl_text": "Right-to-left paragraphs in the Word file: {count}. Their words are in "
    "reading order, but this file shows them left to right.",
    "word_tracked_changes": "Tracked changes (insertions and deletions) that nobody accepted "
    "or rejected in this Word file: {count}. This file has the text as if all were accepted. "
    "Accept or reject them in Word, then upload the file again, before you give this to "
    "students.",
}

# What the job page says of what it found and converted (`core.page_checks.TABLE`,
# section "handled"):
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

UNKNOWN_CHECK_MESSAGE = "A check did not pass, so compare it with your PDF closely."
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

SEVERITY_LABELS = {"error": "Must be fixed", "warning": strings.WORTH_A_LOOK}
# Failed checks of a fix accepted with optional notes (`Fix.review == "optional"`): they
# never block anything, so they are labelled as notes, not by severity.
NOTE_LABEL = "Note"

# Confidence words.
CONFIDENCE_WORDS = ((85, "High"), (60, "Medium"), (0, "Low"))


@dataclass(frozen=True)
class Explained:
    """A sentence for the reviewer plus the raw code it explains."""

    text: str
    code: str  # e.g. "latex.allowed_commands: unknown_command", for the secondary line
    known: bool  # False when the code has no message of its own (neutral fallback)
    counted: bool = False  # the sentence already holds the notice's count (a notice's "{count}")


# The same decision when the model gave a reading: its own copy of the picture (for a table, its
# rows as it gave them), which nobody has corrected. It is in no file a student gets until the
# reviewer decides with "Save changes".
PICTURE_TEXT_PROPOSED = (
    "This picture holds writing, a table or values printed on it, and the model's copy of it "
    "could not be relied on. The long description box below holds the model's reading as it gave "
    "it (for a table, its rows), uncorrected, and a part of the picture may be missing from it: "
    "compare it with the picture and correct it, then choose \u201cSave changes\u201d. "
    "\u201cSave for later\u201d keeps the figure waiting. Until you save it, it is in no file "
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


# A page kept as an image that its job asked to be read and that was tried
# (`outcome.not_read_pages`, ux-instructor row 6): whatever it was kept for, it could not be
# read this time. "Upload again with the box checked" is for a page that was never sent.
NOT_READ_CODES = frozenset({"scanned_page", "handwritten_page", "unread_page"})
NOT_READ_REASON = (
    "This page was sent to be read from an image, but it could not be read this time, so it is "
    "kept as an image, marked “Not converted”."
)
NOT_READ_NOTICE = "Sent to be read from an image, not read this time: the page is kept as an image."


# The two reasons that point to the scan option, where it is offered: the way to ask is the
# document's button (`states.read_pages_step`, ux-instructor row 8), not a new upload, and what
# reading such pages uses is added (`outcome.image_pages_cost_offered`), as everywhere else the
# option is offered. A page its job asked to be read is `NOT_READ_REASON` instead.
SCAN_OPTION_REASONS = ("handwritten_page", "scanned_page")
READ_PAGES_ROUTE = "“Read the pages kept as pictures” on the document's page reads it."


def explain_reason(reason: str, *, scan_cost: str = "", not_read: bool = False) -> Explained:
    """The sentence for a stored reason. `scan_cost`: what reading scanned or handwritten
    pages uses, added to the reasons that tell the person to ask for them to be read.
    `not_read`: the item's page was sent to be read and was not (`NOT_READ_CODES`)."""
    if not_read and reason in NOT_READ_CODES:
        return Explained(NOT_READ_REASON, reason, known=True)
    text = REASON_MESSAGES.get(reason)
    if text is not None and scan_cost and reason in SCAN_OPTION_REASONS:
        text = f"{text} {READ_PAGES_ROUTE} {scan_cost}"
    return Explained(text or UNKNOWN_REASON_MESSAGE, reason, known=text is not None)


# The same two codes for a page the page reader converted (`pipeline.notices.from_medium`: no
# figure stands for it, so its notice has no element): it was read, not kept as a picture.
CONVERTED_NOTICE_MESSAGES: dict[str, str] = {
    "handwritten_page": "Handwritten, read from a picture of the page and converted to text: "
    "small errors are possible, so compare it with the original.",
    "handwriting_on_page": "Handwriting on a typed page, read from a picture of it and "
    "converted to text: small errors are possible, so compare it with the original.",
}


def explain_notice(notice: Notice, *, not_read: bool = False) -> Explained:
    """The sentence for a notice, with its "{count}" filled: every screen that prints a notice
    goes through here, so none shows the placeholder. `not_read`: as in `explain_reason`."""
    if not_read and notice.code in NOT_READ_CODES:
        return Explained(NOT_READ_NOTICE, notice.code, known=True)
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
