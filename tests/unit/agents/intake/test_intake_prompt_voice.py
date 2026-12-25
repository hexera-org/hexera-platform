# Responsibility: Verify the older intake's text to a model speaks in the product's plain voice (wave 10: "we/our/us"
#   only in support or infrastructure lines, text to a model included): the brief reader's system text and the plan
#   step sorter's labels block (re-audit 12 intake D4-D5).
# Boundaries: pure - the prompt strings only; no model, no storage.
from __future__ import annotations

import re

import pytest

from meshpipeline.agents.intake import brief_reader as BR
from meshpipeline.agents.intake import plan_go as PG

_WE = re.compile(r"\b(?:we|our|us)\b", re.I)


@pytest.mark.parametrize("name,text", [("brief_reader.SYSTEM", BR.SYSTEM),
                                       ("plan_go._block_labels", PG._block_labels())])
def test_text_to_the_model_has_no_product_we(name, text):
    assert not _WE.search(text), (name, _WE.findall(text))
