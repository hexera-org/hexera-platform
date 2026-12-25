# Responsibility: Pin the split between the two budgets Hexera's own FEA mesh pass gets inside CRS - the short one on
#                 the INPUT and the generous one on the DELIVERED OUTPUT (the handoff) - and the delivery reserve that
#                 has to hold the handoff pass.
# Boundaries: no CAD, no mesher, no worker pool: this measures the budget arithmetic and the phase flag only.
from __future__ import annotations

import pytest

from meshpipeline.cad.repair import limits
from meshpipeline.cad.repair.verdict import wall
from meshpipeline.cad.repair.verdict.product_member import ProductFEA, product_timeout_s


@pytest.fixture(autouse=True)
def _scale_one():
    wall.set_member_scale(1.0)
    yield
    wall.set_member_scale(None)


# ------------------------------------------------------------------------------- the two budgets are different

def test_the_input_pass_keeps_the_short_budget():
    assert product_timeout_s() == limits.PRODUCT_TIMEOUT_S
    assert not wall.delivering()


def test_the_handoff_pass_gets_the_long_budget():
    with wall.delivering_pass():
        assert wall.delivering()
        assert product_timeout_s() == limits.PRODUCT_DELIVER_TIMEOUT_S


def test_the_handoff_budget_is_longer_than_the_input_budget():
    # the whole point: a pass whose answer the customer gets is not judged on the input's clock
    assert limits.PRODUCT_DELIVER_TIMEOUT_S > limits.PRODUCT_TIMEOUT_S


def test_both_budgets_scale_with_the_part():
    wall.set_member_scale(2.0)
    assert product_timeout_s() == 2.0 * limits.PRODUCT_TIMEOUT_S
    with wall.delivering_pass():
        assert product_timeout_s() == 2.0 * limits.PRODUCT_DELIVER_TIMEOUT_S


def test_the_phase_is_restored_after_the_handoff():
    with wall.delivering_pass():
        pass
    assert not wall.delivering()
    assert product_timeout_s() == limits.PRODUCT_TIMEOUT_S


def test_an_exception_never_leaves_the_handoff_phase_set():
    with pytest.raises(RuntimeError), wall.delivering_pass():
        raise RuntimeError("the delivery failed")
    assert not wall.delivering()


def test_nesting_restores_the_outer_phase():
    with wall.delivering_pass(), wall.delivering_pass():
        assert wall.delivering()
    assert not wall.delivering()


# ------------------------------------------------------------------------------- the verdict cache key

def test_the_two_budgets_do_not_share_a_verdict_cache_key():
    # a `timeout` recorded under the input's short budget is not an answer to the handoff's longer question
    member = ProductFEA()
    on_input = member.config["budget_s"]
    with wall.delivering_pass():
        on_handoff = member.config["budget_s"]
    assert on_input != on_handoff
    assert on_input == limits.PRODUCT_TIMEOUT_S
    assert on_handoff == limits.PRODUCT_DELIVER_TIMEOUT_S


# ------------------------------------------------------------------------------- the delivery reserve holds it

def test_the_reserve_holds_the_handoff_pass():
    r = limits.deliver_reserve_s(700.0, 1.0, target_pass_s=limits.PRODUCT_DELIVER_TIMEOUT_S, file_wall_s=5400.0)
    assert r >= limits.PRODUCT_DELIVER_TIMEOUT_S


def test_the_reserve_is_not_sized_by_a_truncated_input_measurement_alone():
    # the input verdict's seconds are themselves cut by the input's short budget, so they must not be the only term
    from_input_only = limits.deliver_reserve_s(700.0, 1.0, file_wall_s=5400.0)
    with_handoff = limits.deliver_reserve_s(700.0, 1.0, target_pass_s=limits.PRODUCT_DELIVER_TIMEOUT_S,
                                            file_wall_s=5400.0)
    assert with_handoff > from_input_only


def test_the_reserve_never_takes_more_than_its_share_of_the_file_wall():
    # else the loop fitted inside what the reserve leaves (`loop.fit_loop_wall`) gets nothing
    wall_s = 5400.0
    r = limits.deliver_reserve_s(700.0, 3.0, target_pass_s=3.0 * limits.PRODUCT_DELIVER_TIMEOUT_S,
                                 file_wall_s=wall_s)
    assert r == pytest.approx(limits.DELIVER_RESERVE_MAX_SHARE * wall_s)
    assert r < wall_s


def test_the_old_floor_still_holds_with_no_target_pass():
    assert limits.deliver_reserve_s(None) == limits.DELIVER_RESERVE_MIN_S
