"""Explainable relationship-category rules for FRIEDEN PROXY CRM.

Quotation workflow statuses are distinct from the company's relationship category.
Only customer acceptance (or a separately awarded project) establishes Green.
"""
from dataclasses import dataclass


# A superseded quotation marked Revised remains in the audit trail, but it is
# no longer awaiting a customer decision. A new revision starts as Draft.
FOLLOW_UP_QUOTATION_STATUSES = ("Sent to Customer", "Under Negotiation")


@dataclass(frozen=True)
class RelationshipAssessment:
    category: str
    reason: str


def assess_relationship(
    *,
    manually_at_risk: bool = False,
    manual_risk_reason: str | None = None,
    accepted_quotation_count: int = 0,
    awarded_project_count: int = 0,
    follow_up_quotation_count: int = 0,
) -> RelationshipAssessment:
    """Prioritise manual risk, accepted business, open customer quotations, then new lead.

    Draft, Pending Approval, internally Approved and superseded Revised quotations
    do not move a company into Yellow. Sent to Customer and Under Negotiation do.
    Rejected and Expired quotations are closed. An internal Approved status is not
    customer acceptance and does not establish Green.
    """
    accepted_quotation_count = max(0, int(accepted_quotation_count or 0))
    awarded_project_count = max(0, int(awarded_project_count or 0))
    follow_up_quotation_count = max(0, int(follow_up_quotation_count or 0))

    if manually_at_risk:
        return RelationshipAssessment(
            "red", (manual_risk_reason or "Manual At Risk review is active.")[:160]
        )

    if accepted_quotation_count or awarded_project_count:
        if accepted_quotation_count and awarded_project_count:
            reason = (
                f"Auto assessment: {accepted_quotation_count} customer-accepted quotation(s) "
                f"and {awarded_project_count} awarded/active project(s)."
            )
        elif accepted_quotation_count:
            reason = (
                f"Auto assessment: {accepted_quotation_count} customer-accepted quotation(s); "
                "business has been awarded. Other quotations remain independent."
            )
        else:
            reason = f"Auto assessment: {awarded_project_count} awarded/active project(s) recorded."
        return RelationshipAssessment("green", reason[:160])

    if follow_up_quotation_count:
        noun = "quotation" if follow_up_quotation_count == 1 else "quotations"
        reason = (
            f"Auto assessment: {follow_up_quotation_count} open customer-facing {noun} "
            "require follow-up; no accepted business is recorded yet."
        )
        return RelationshipAssessment("yellow", reason[:160])

    return RelationshipAssessment(
        "new", "Auto assessment: no customer-accepted business or open customer quotation follow-ups recorded."
    )


RELATIONSHIP_CHART_PALETTE = {
    "new": "#8B70BE",
    "follow_up": "#D5A13D",
    "won": "#2C9875",
    "risk": "#C66B70",
}


def relationship_mix_chart(new_leads: int, follow_ups: int, business_won: int, at_risk: int):
    """Return a safe CSS conic-gradient and accessible legend for the dashboard donut."""
    raw = [
        ("New Lead", max(0, int(new_leads or 0)), RELATIONSHIP_CHART_PALETTE["new"]),
        ("Follow-up", max(0, int(follow_ups or 0)), RELATIONSHIP_CHART_PALETTE["follow_up"]),
        ("Business Won", max(0, int(business_won or 0)), RELATIONSHIP_CHART_PALETTE["won"]),
        ("At Risk", max(0, int(at_risk or 0)), RELATIONSHIP_CHART_PALETTE["risk"]),
    ]
    total = sum(count for _, count, _ in raw)
    legend = []
    if total == 0:
        for label, count, color in raw:
            legend.append({"label": label, "count": count, "percent": 0.0, "color": color})
        return "conic-gradient(#e8ded2 0% 100%)", legend

    stops = []
    cumulative = 0.0
    for index, (label, count, color) in enumerate(raw):
        percent = (count / total) * 100.0
        start = cumulative
        cumulative = 100.0 if index == len(raw) - 1 else cumulative + percent
        stops.append(f"{color} {start:.2f}% {cumulative:.2f}%")
        legend.append({
            "label": label, "count": count,
            "percent": round(percent, 1), "color": color,
        })
    return "conic-gradient(" + ", ".join(stops) + ")", legend
