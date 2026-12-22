"""Shared helpers for the equation and figure step tests (no tests in this module).

The step tests run the production `models.router.call_with_fallback`.
"""

from __future__ import annotations

from readablestem.config import Settings
from readablestem.core.types import Element, Kind

# The fields of a figure answer beyond its alt text, for a figure that needs none of them.
NO_FIGURE_DETAILS = {
    "long_description": "",
    "long_description_unsure": False,
    "data_table": None,
    "table": None,
    "values_printed": False,
    "colour_only": False,
}


def make_settings(**kw) -> Settings:
    """Settings that ignore any local .env (thresholds: accept 0.85, abstain 0.4), with the
    OpenAI models: the step tests name MAIN_MODEL and CHEAP_MODEL and replay their answers."""
    kw.setdefault("model_provider", "openai")
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


def equation_element(
    *,
    display: str | None = "block",
    text: str | None = None,
    element_id: str = "p1-e3",
    reasons: list[str] | None = None,
) -> Element:
    return Element(
        id=element_id,
        kind=Kind.EQUATION,
        page=0,
        bbox=(72.0, 100.0, 300.0, 130.0),
        order=3,
        text=text,
        display=display,  # type: ignore[arg-type]
        reasons=reasons or [],
    )


def figure_element(
    *,
    bbox: tuple[float, float, float, float] = (72.0, 200.0, 400.0, 420.0),
    caption: str | None = None,
    element_id: str = "p1-e5",
) -> Element:
    return Element(id=element_id, kind=Kind.FIGURE, page=0, bbox=bbox, order=5, caption=caption)
