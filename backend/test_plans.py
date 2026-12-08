from plans import PLANS, plan_includes


def test_each_plan_includes_the_cheaper_ones():
    assert list(PLANS) == ["starter", "pro", "plus"]
    assert plan_includes("plus", "pro") and plan_includes("plus", "starter") and plan_includes("pro", "pro")
    assert not plan_includes("pro", "plus") and not plan_includes("starter", "pro")
    # A plan we don't know gets nothing extra.
    assert not plan_includes("gold", "starter")
