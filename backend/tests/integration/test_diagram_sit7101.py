"""Diagram mode on the real SiT7101 datasheet (private fixture; skipped when it is absent).

The fixture is never opened by the test code itself, only handed to the renderer, and its
text is never printed or asserted verbatim: assertions use booleans so a failure shows no
datasheet content. The vision model is a fake OpenAI server, so no key or network is needed.
"""

from __future__ import annotations

import base64
import io
from pathlib import Path
from uuid import uuid4

import openai
import pytest
from PIL import Image

from procurement_app.diagram.adapters.outbound.openai_compat.vision import OpenAICompatVision
from procurement_app.diagram.application.ask_region import AskAboutRegion
from procurement_app.diagram.domain.models import RegionQuestion
from procurement_app.library.adapters.outbound.pdfium.renderer import MAX_CROP_PX, PdfiumRenderer
from procurement_app.shared.kernel import BBox
from tests.fake_vision_server import FakeVisionServer, serve
from tests.fakes import FakeFileLocator

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "sit7101.pdf"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not FIXTURE.is_file(), reason="private fixture sit7101.pdf is not present"),
]

PAGE_ONE = BBox(0.0, 0.0, 1.0, 1.0)


def test_page_one_words_and_crop_reach_the_vision_model(tmp_path: Path) -> None:
    doc = uuid4()
    (tmp_path / f"{doc}.pdf").symlink_to(FIXTURE)  # the locator serves it; nothing is copied
    fake = FakeVisionServer(reply="CLK is pin 6.")
    with serve(fake) as url:
        client = openai.OpenAI(base_url=url, api_key="sk-test", timeout=30.0, max_retries=0)
        use_case = AskAboutRegion(
            files=FakeFileLocator(tmp_path),
            renderer=PdfiumRenderer(),
            vision=OpenAICompatVision(client, model="vision-test", provider="openai"),
        )
        result = use_case.execute(RegionQuestion(doc, 1, PAGE_ONE, "which pin is CLK?"))

    sent = fake.requests[0]["messages"][1]["content"]
    data_url = sent[1]["image_url"]["url"]
    crop = base64.b64decode(data_url.split(",", 1)[1])
    image = Image.open(io.BytesIO(crop))
    clk_in_text_layer = "CLK" in result.region_text
    words_were_sent = result.region_text[:200] in sent[0]["text"]
    assert result.text == "CLK is pin 6."
    assert clk_in_text_layer, "the page-1 text layer has no 'CLK' word"
    assert words_were_sent
    assert crop == result.crop_png and max(image.size) <= MAX_CROP_PX
