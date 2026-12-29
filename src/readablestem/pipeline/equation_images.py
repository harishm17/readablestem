"""Equations pasted as pictures: MathType and Word's "paste as picture", an equation editor
exported to PNG, a PowerPoint slide's formula saved as an image.

Layout finds raster images and, until this module, called every one a figure: the figure
step wrote alt text for it and nothing checked the formula. A picture of an equation has no
text layer, so there is nothing to cross-check a transcription with, and a description
("a fraction with 18 below T") is not what a student needs: the equation step reads it
like any other equation, and because nothing can confirm the reading it is always a decision
for the instructor (`equation_step.NO_TEXT_LAYER_CODE`).

`looks_like_equation` decides from the picture and where it sits, nothing else (no model):

- size: not larger than a few lines of text (`MAX_HEIGHT_BODY` x the body size, never
  taller than `MAX_HEIGHT_PT`), and wide enough to hold a symbol;
- ink: dark marks on a white ground, almost no colour (`MAX_COLOUR`), a few percent of the
  area inked (`MIN_INK`..`MAX_INK`): not a photograph, a painted diagram or a filled chart;
- shape: the marks are many and glyph-sized (`MIN_COMPONENTS` connected pieces), and no
  single piece frames the picture (a plot's axes or a box around a drawing span most of its
  width and height, a fraction bar or a bracket spans one of the two).

A picture with a caption ("Figure 2.1") is a figure whatever it looks like; layout checks
that before it asks here. Pictures that pass this test but are not equations (a small
diagram of dark lines on white) reach the equation step, which answers "not an equation"
and leaves the picture in the output, flagged: the cost of a wrong guess is one decision.
"""

from __future__ import annotations

# `Element.reasons` of an equation that is a picture.
REASON = "equation image"
