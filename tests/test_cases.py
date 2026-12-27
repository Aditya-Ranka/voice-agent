"""The case runner must be able to fail, or its results would prove nothing."""

import pytest

from voice_agent.cases import CASES, check, fresh

GOOD = {"outcome": "urgent", "slot": "11-1", "kinds": ["key", "speech"], "handoffs": [{}],
        "lines": [("Agent", "Please switch it off and unplug it. I am alerting our team right now.")]}
BURNING = next(case for case in CASES if case.name == "6")


def test_all_eight_cases_and_all_ten_visits_are_covered():
    assert {case.name[0] for case in CASES if case.name != "extra"} == set("12345678")
    assert sorted(case.visit_id for case in CASES) == list(range(1, 11))


def test_the_expected_result_passes():
    assert check(BURNING, GOOD) == []


@pytest.mark.parametrize("wrong", [
    {"outcome": "confirmed"}, {"slot": None}, {"kinds": ["key"]}, {"handoffs": []},
    {"lines": [("Customer", "switch it off and unplug it, alerting our team right now")]},
])
def test_any_difference_is_reported(wrong):
    assert check(BURNING, GOOD | wrong)


def test_cases_only_start_on_fresh_tables(db):
    assert fresh(db)
    db.execute("INSERT INTO call_responses (call_id, turn, visit_id, kind) VALUES ('x', 1, 1, 'no_answer')")
    assert not fresh(db)
