from __future__ import annotations

from procurement_app.qa.domain.models import Answer, resolve_citations
from tests.conftest import make_passage


def test_valid_markers_become_citations() -> None:
    sources = (make_passage("VDD max 3.47 V", page=5), make_passage("Start-up 10 ms", page=4))
    answer = resolve_citations("VDD is 3.47 V [1]; start-up 10 ms [2] [1].", sources)
    assert [c.marker for c in answer.citations] == [1, 2]
    assert [c.page for c in answer.citations] == [5, 4]
    assert answer.citations[0].document_id == sources[0].document_id
    assert answer.is_grounded


def test_invalid_markers_are_removed() -> None:
    answer = resolve_citations("Claim [3] and [0].", (make_passage(),))
    assert answer.text == "Claim  and ."
    assert not answer.is_grounded


def test_no_sources_means_ungrounded() -> None:
    assert not Answer(text="Not found in the provided datasheets.").is_grounded
    assert resolve_citations("x [1]", ()).citations == ()
