"""The page for accessibility offices (/for-accessibility-offices) and its one-page summary.

The facts on both come from the settings, through the same list the privacy page is written
from (`web.recipients`), so the offices page, the summary and the privacy notice cannot
disagree about who receives a document or what is switched on.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from markupsafe import Markup

from readablestem.pipeline import export_docx
from readablestem.web.recipients import privacy_context

if TYPE_CHECKING:
    from readablestem.config import Settings

# Daily database backups are kept this long (docs/deploy-railway.md, "Backups").
BACKUP_DAYS = 6
PAGE_PATH = "/for-accessibility-offices"
SUMMARY_PATH = "/for-accessibility-offices/summary"
SUMMARY_FILENAME = "readablestem-for-accessibility-offices.html"
# The downloadable summary of what is kept, for how long, who receives it and how it is deleted.
RETENTION_PATH = "/privacy/retention"
RETENTION_FILENAME = "readablestem-retention-summary.html"
SUMMARY_CSS = Path(__file__).resolve().parent / "static" / "offices-summary.css"


# The pilot checklist in short, for the one-page summary; the page words the same eight steps
# at more length (templates/offices.html, "Pilot checklist"). A test counts both.
PILOT_STEPS = (
    "Pick one course and one document, with no student records in it.",
    "Read the privacy notice with your privacy or legal contact.",
    "The instructor uploads the PDF and works through every decision on the review screen.",
    "Check the file with your own screen readers.",
    "Check it with the checker and review your office normally uses. No result is claimed.",
    "Post it in the course and open it as a student would.",
    "Download the file and the review record before the document is deleted.",
    "Tell us what was wrong or missing.",
)


def offices_context(settings: Settings) -> dict[str, Any]:
    """The variables both templates render with, besides the page-wide ones."""
    context = privacy_context(settings)
    context |= {
        "page_path": PAGE_PATH,
        "summary_path": SUMMARY_PATH,
        "summary_filename": SUMMARY_FILENAME,
        # The companies that receive pictures of a document, in the privacy page's order.
        "model_names": " and ".join(r.name for r in context["recipients"] if r.gets_documents),
        # Word downloads need pandoc on the server; the data flow names the formats.
        "word_export": export_docx.available(),
        "backup_days": BACKUP_DAYS,
        "pilot_steps": PILOT_STEPS,
        "retention_hours": settings.retention_hours,
        "opt_in_days": settings.opt_in_retention_days,
    }
    return context


def summary_style_tag() -> Markup:
    """The summary's stylesheet as an inline <style>: the file is downloaded on its own, so it
    cannot link the site's CSS."""
    return Markup("<style>\n{}</style>").format(Markup(SUMMARY_CSS.read_text(encoding="utf-8")))
