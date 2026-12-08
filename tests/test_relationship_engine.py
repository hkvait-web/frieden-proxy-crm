import pytest
from relationship_engine import assess_relationship, FOLLOW_UP_QUOTATION_STATUSES


@pytest.mark.parametrize("kwargs,expected", [
    ({}, "new"),
    ({"accepted_quotation_count": 1}, "green"),
    ({"awarded_project_count": 1}, "green"),
    ({"follow_up_quotation_count": 1}, "yellow"),
    ({"accepted_quotation_count": 1, "follow_up_quotation_count": 3}, "green"),
    ({"follow_up_quotation_count": 3}, "yellow"),
    ({"manually_at_risk": True, "accepted_quotation_count": 5}, "red"),
    ({"manually_at_risk": True, "manual_risk_reason": "Payment risk", "follow_up_quotation_count": 2}, "red"),
])
def test_relationship_category_priorities(kwargs, expected):
    assert assess_relationship(**kwargs).category == expected


def test_internal_approval_does_not_mean_customer_acceptance():
    # The category engine only accepts customer-accepted counts, never an internal approval.
    assert assess_relationship(follow_up_quotation_count=0).category == "new"


def test_multiple_quotations_keep_company_green_after_one_acceptance():
    result = assess_relationship(accepted_quotation_count=1, follow_up_quotation_count=4)
    assert result.category == "green"
    assert "Other quotations remain independent" in result.reason


def test_superseded_revised_quotation_is_not_an_open_customer_follow_up():
    assert FOLLOW_UP_QUOTATION_STATUSES == ("Sent to Customer", "Under Negotiation")
    assert "Revised" not in FOLLOW_UP_QUOTATION_STATUSES


def test_relationship_mix_chart_handles_empty_portfolio():
    from relationship_engine import relationship_mix_chart
    gradient, legend = relationship_mix_chart(0, 0, 0, 0)
    assert gradient.startswith("conic-gradient(")
    assert [item["count"] for item in legend] == [0, 0, 0, 0]
    assert all(item["percent"] == 0.0 for item in legend)


def test_relationship_mix_chart_percentages_sum_to_one_hundred():
    from relationship_engine import relationship_mix_chart
    gradient, legend = relationship_mix_chart(2, 3, 4, 1)
    assert gradient.startswith("conic-gradient(")
    assert sum(item["count"] for item in legend) == 10
    assert sum(item["percent"] for item in legend) == 100.0
    assert [item["label"] for item in legend] == ["New Lead", "Follow-up", "Business Won", "At Risk"]
