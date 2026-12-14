"""pipeline.contrast: WCAG contrast, which tells coloured text from body text."""

from __future__ import annotations

import pytest

from readablestem.pipeline.contrast import (
    WHITE,
    contrast_ratio,
    relative_luminance,
)


def test_contrast_matches_the_wcag_reference_values():
    assert contrast_ratio((0, 0, 0), WHITE) == pytest.approx(21.0)
    assert contrast_ratio(WHITE, WHITE) == pytest.approx(1.0)
    # Well-known values: #767676 is the lightest grey at 4.5:1, pure red is 4.0:1.
    assert contrast_ratio((0x76, 0x76, 0x76), WHITE) == pytest.approx(4.54, abs=0.01)
    assert contrast_ratio((255, 0, 0), WHITE) == pytest.approx(4.0, abs=0.01)
    assert contrast_ratio((0, 0, 255), WHITE) == pytest.approx(8.59, abs=0.01)
    assert contrast_ratio(WHITE, (0, 0, 0)) == contrast_ratio((0, 0, 0), WHITE)  # symmetric
    assert relative_luminance((255, 255, 255)) == pytest.approx(1.0)
