# Responsibility: The workspace tests' fake ledger speaks the product's status words (application/build_ledger_record
#   .STATUS_WORDS), so a delivered-with-concerns or not-reviewed build reads as the product says it, not as its raw key.
from __future__ import annotations

import pytest

from meshpipeline.application import build_ledger_record as R


@pytest.mark.parametrize("status", sorted(R.STATUS_WORDS))
def test_a_finished_build_reads_the_products_status_words(fake_ledger, status):
    n = fake_ledger.reserve_build("s1", parent=None, study_id=None, round=None, started_by="opus",
                                  worker_mode=None, engine="gmsh")
    fake_ledger.finish_build("s1", n, status=status)
    assert fake_ledger.get_build("s1", n).status_words == R.STATUS_WORDS[status]


def test_concerns_and_not_reviewed_are_not_raw_keys(fake_ledger):
    for status, words in (("concerns", "Delivered with concerns"), ("not_reviewed", "Delivered, not reviewed")):
        n = fake_ledger.reserve_build("s1", parent=None, study_id=None, round=None, started_by="opus",
                                      worker_mode=None, engine="gmsh")
        fake_ledger.finish_build("s1", n, status=status)
        assert fake_ledger.get_build("s1", n).status_words == words
