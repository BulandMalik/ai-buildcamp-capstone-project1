from __future__ import annotations

from uuid import uuid4

from procurement_app.library.domain.models import FigureDescription
from procurement_app.library.domain.retrieval import reciprocal_rank_fusion


def test_rrf_rewards_agreement_between_retrievers() -> None:
    a, b, c, d = uuid4(), uuid4(), uuid4(), uuid4()
    fused = reciprocal_rank_fusion([[a, b, c], [c, d, a]], limit=4)
    assert [i for i, _ in fused][:2] == [a, c]  # in both lists beats rank 1 in one
    assert {i for i, _ in fused} == {a, b, c, d}
    assert fused[0][1] == 1 / 61 + 1 / 63


def test_rrf_edge_cases() -> None:
    a = uuid4()
    assert reciprocal_rank_fusion([], limit=5) == []
    assert reciprocal_rank_fusion([[a]], limit=0) == []
    assert reciprocal_rank_fusion([[], [a]], limit=5) == [(a, 1 / 61)]


def test_figure_description_text_marks_values_approximate() -> None:
    d = FigureDescription(
        "Phase noise vs offset at 10 MHz", "dBc/Hz, Offset (Hz)", "| 1 Hz | -90 |"
    )
    text = d.to_text("Figure 7")
    assert text.startswith("Figure 7: Phase noise")
    assert "Text in figure: dBc/Hz" in text
    assert "(approximate)" in text and "| 1 Hz | -90 |" in text
    assert FigureDescription("Photo of package", " ").to_text(None) == "Photo of package"
