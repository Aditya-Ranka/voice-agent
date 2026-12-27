"""The scheduling rules, with no model and no database."""

from itertools import product

import pytest

from voice_agent.solver import SLOTS, Job, Technician, solve

WASH, AC = "washing machine", "air conditioner"


def tech(id, skills, *slots):
    return Technician(id, frozenset(skills), frozenset(slots))


def test_waiting_list_is_served_by_longest_wait():
    plan = solve([Job("first", WASH), Job("second", WASH)], [tech(1, [WASH], "2-4")])
    assert plan == {"first": (1, "2-4")}


def test_a_skill_is_required():
    assert solve([Job("a", AC)], [tech(1, [WASH], "9-11")]) == {}


def test_one_impossible_job_does_not_stop_the_others():
    assert solve([Job("a", "water purifier"), Job("b", WASH)], [tech(1, [WASH], "9-11")]) == {"b": (1, "9-11")}


def test_a_booked_visit_keeps_its_slot_and_technician():
    plan = solve([Job("a", WASH, "9-11", 2)], [tech(1, [WASH], "9-11", "2-4"), tech(2, [WASH], "9-11")])
    assert plan == {"a": (2, "9-11")}


def test_technicians_swap_to_make_room_but_the_time_stays():
    """Only technician 2 can repair the AC, so the washing machine moves to technician 1."""
    jobs = [Job("booked", WASH, "9-11", 2), Job("waiting", AC)]
    plan = solve(jobs, [tech(1, [WASH], "9-11"), tech(2, [WASH, AC], "9-11")])
    assert plan == {"booked": (1, "9-11"), "waiting": (2, "9-11")}


def test_a_wish_comes_before_the_waiting_list_and_frees_the_old_slot():
    jobs = [Job("waiting", WASH), Job("wish", WASH, "9-11", 1, wish="2-4")]
    assert solve(jobs, [tech(1, [WASH], "9-11", "2-4")]) == {"wish": (1, "2-4"), "waiting": (1, "9-11")}


def test_a_wish_that_does_not_fit_keeps_the_old_slot():
    jobs = [Job("wish", WASH, "9-11", 1, wish="2-4"), Job("other", WASH, "2-4", 1)]
    plan = solve(jobs, [tech(1, [WASH], "9-11", "2-4")])
    assert plan == {"wish": (1, "9-11"), "other": (1, "2-4")}


@pytest.mark.parametrize("wishes", list(product([None, *SLOTS], repeat=2)))
def test_no_slot_is_ever_used_twice_and_the_result_repeats(wishes):
    techs = [tech(1, [WASH], *SLOTS), tech(2, [WASH, AC], "9-11", "11-1")]
    jobs = [Job("a", WASH, "9-11", 1, wishes[0]), Job("b", AC, "9-11", 2, wishes[1]),
            Job("c", WASH, "2-4", 1), *(Job(f"w{i}", [AC, WASH][i % 2]) for i in range(5))]
    plan = solve(jobs, techs)
    assert len(set(plan.values())) == len(plan)
    assert {"a", "b", "c"} <= plan.keys()  # Nobody booked is pushed out.
    assert plan == solve(jobs, techs)


def test_a_waiting_customer_stays_in_the_slot_a_person_chose():
    assert solve([Job("w", WASH, wish="4-6")], [tech(1, [WASH], *SLOTS)]) == {"w": (1, "4-6")}
