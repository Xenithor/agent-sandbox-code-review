from src.nodes import MAX_ROUNDS, route_after_verify
from src.schemas import Decision, Issue, ReviewOutput, VerifyOutput


def issue():
    return Issue(line=1, type="logic_error", severity="low",
                 description="d", suggestion="s")


def state(issues, verdicts, attempts):
    return {
        "review": ReviewOutput(issues=issues),
        "verify": VerifyOutput(decisions=verdicts),
        "attempts": attempts,
    }


def test_all_rejected_goes_back_to_reviewer():
    decisions = [Decision(index=0, verdict="rejected", reason="r")]
    assert route_after_verify(state([issue()], decisions, 1)) == "reviewer"


def test_all_rejected_at_max_rounds_goes_to_summarizer():
    decisions = [Decision(index=0, verdict="rejected", reason="r")]
    assert route_after_verify(state([issue()], decisions, MAX_ROUNDS)) == "summarizer"


def test_partial_rejected_goes_to_summarizer():
    decisions = [
        Decision(index=0, verdict="rejected", reason="r"),
        Decision(index=1, verdict="confirmed", reason="r"),
    ]
    assert route_after_verify(state([issue(), issue()], decisions, 1)) == "summarizer"


def test_no_issues_goes_to_summarizer():
    assert route_after_verify(state([], [], 1)) == "summarizer"
