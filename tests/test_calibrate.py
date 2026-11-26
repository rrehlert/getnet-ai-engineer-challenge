import pytest

from scripts.calibrate import cohen_kappa


def test_kappa_is_one_on_perfect_agreement():
    a = ["pass", "fail", "pass", "fail"]
    assert cohen_kappa(a, a) == 1.0


def test_kappa_is_zero_when_agreement_is_only_chance():
    # The Judge always passes: raw agreement 50% equals chance agreement.
    judge = ["pass", "pass", "pass", "pass"]
    human = ["pass", "fail", "pass", "fail"]
    assert cohen_kappa(judge, human) == 0.0


def test_kappa_on_a_worked_example():
    # 10 items: both pass 4, both fail 3, Judge pass/human fail 2, Judge fail/human pass 1.
    # po = 0.7; Judge pass 0.6, human pass 0.5; pe = 0.6*0.5 + 0.4*0.5 = 0.5; κ = 0.2/0.5 = 0.4
    judge = ["pass"] * 4 + ["fail"] * 3 + ["pass"] * 2 + ["fail"]
    human = ["pass"] * 4 + ["fail"] * 3 + ["fail"] * 2 + ["pass"]
    assert cohen_kappa(judge, human) == pytest.approx(0.4)


def test_kappa_is_undefined_when_both_raters_use_one_label():
    assert cohen_kappa(["pass", "pass"], ["pass", "pass"]) is None
    assert cohen_kappa([], []) is None
