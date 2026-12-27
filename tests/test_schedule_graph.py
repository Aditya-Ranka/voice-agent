"""Building the schedule: a fake judge, the real database rules, and MongoDB in memory."""

from collections import defaultdict

import pytest
from conftest import Collection, Crash, CrashingSaver
from langgraph.checkpoint.memory import InMemorySaver

from voice_agent.db import postgres
from voice_agent.models import ModelsFailed
from voice_agent.schedule_graph import ScheduleGraph, run_schedule
from voice_agent.schemas import Judgement, Judgements


class Office:
    """The day after the calls: everyone confirmed, unless a test says otherwise."""

    def __init__(self, pg):
        self.pg, self.mongo, self.saver = pg, defaultdict(Collection), InMemorySaver()
        self.ratings, self.asked = {}, None
        pg.execute("UPDATE schedule SET status = 'confirmed', reason = 'The customer agreed.'")

    def judge(self, cases):
        return Judgements(cases=[
            Judgement(**{"case_id": c["id"], "urgency": "low", "clear": True, "reason": "Fine.",
                         **self.ratings.get(c["id"], {})}) for c in cases
        ])

    def graph(self, judge=None):
        return ScheduleGraph(self.pg, self.mongo, judge or self.judge).compile(self.saver)

    def plan(self, judge=None, **answers):
        def review(cases):
            self.asked = {c["id"]: c for c in cases}
            return answers
        self.asked = None
        self.state = run_schedule(self.graph(judge), review)
        return self.rows()

    def rows(self):
        return {r["name"]: r for r in postgres.load_visits(self.pg, postgres.tomorrow())}

    def set(self, visit_id, status, reason="No answer, tried twice.", wanted=None):
        self.pg.execute("UPDATE schedule SET status = %s, reason = %s WHERE visit_id = %s", (status, reason, visit_id))
        self.pg.execute("UPDATE visits SET wanted_slot = %s WHERE id = %s", (wanted, visit_id))

    def cancel(self, visit_id):
        self.pg.execute("DELETE FROM schedule WHERE visit_id = %s", (visit_id,))

    def left_out(self):
        return {item["customer"]: item["decision"] for item in self.state["left_out"]}

    def logged(self, about):
        return next(d for key, d in self.mongo["decision_logs"].items() if key.endswith(about))


@pytest.fixture
def office(db):
    return Office(db)


def test_a_full_confirmed_day_needs_no_person_and_does_not_change(office):
    before = office.rows()
    assert office.plan() == before
    assert office.asked is None
    assert office.left_out() == {"Neha Joshi": "still_waiting", "Vikram Rao": "still_waiting",
                                 "Salma Sheikh": "still_waiting", "Tara Menon": "not_placed"}


def test_a_freed_slot_goes_to_the_waiting_list_as_provisional(office):
    office.cancel(1)  # Ramesh, 9-11: washing machine or refrigerator
    neha = office.plan()["Neha Joshi"]
    assert (neha["slot"], neha["technician_id"], neha["status"]) == ("9-11", 1, "provisional")
    assert "after 9 days" in neha["reason"]


def test_running_again_changes_nothing_and_adds_nobody_twice(office):
    office.cancel(1)
    office.set(2, "unconfirmed", "No clear time.", wanted="2-4")
    first = office.plan()
    assert office.plan() == first


def test_every_booking_has_a_reason_and_a_log(office):
    office.cancel(1)
    rows = office.plan()
    assert all(r["reason"] for r in rows.values())
    logs = [key for key in office.mongo["decision_logs"] if ":result-" in key]
    assert len(logs) == len(rows) + len(office.left_out())


# --- Who a person must see ---


@pytest.mark.parametrize("status", ["booked", "held", "unconfirmed"])
def test_unsettled_visits_are_reviewed_and_never_sent_by_default(office, status):
    office.set(1, status)
    rows = office.plan()
    assert office.asked["V1"]["blocking"]
    assert rows["Anita Sharma"]["status"] == "unconfirmed" and rows["Anita Sharma"]["slot"] == "9-11"
    assert office.logged("result-V1")["sent_to_human"]


def test_the_judge_cannot_clear_a_case_the_rules_flagged(office):
    office.set(1, "unconfirmed", "The customer asked us not to call again.")
    office.ratings["V1"] = {"urgency": "low", "clear": True}
    office.plan()
    assert "V1" in office.asked


def test_an_unclear_confirmed_visit_is_shown_but_still_goes_ahead(office):
    office.ratings["V1"] = {"clear": False, "reason": "They also said maybe."}
    rows = office.plan()
    assert "They also said maybe." in office.asked["V1"]["why"] and not office.asked["V1"]["blocking"]
    assert rows["Anita Sharma"]["status"] == "confirmed"


def test_danger_seen_by_the_judge_holds_a_confirmed_visit(office):
    office.ratings["V1"] = {"urgency": "high", "reason": "Water is reaching the socket."}
    row = office.plan()["Anita Sharma"]
    assert row["status"] == "unconfirmed" and "socket" in row["reason"]


def test_danger_words_hold_a_waiting_customer_even_if_the_judge_misses_them(office):
    office.cancel(1)
    office.pg.execute("UPDATE waiting_list SET problem = 'smoke from the motor' WHERE id = 11")
    rows = office.plan()
    assert office.left_out()["Neha Joshi"] == "held_back" and "Neha Joshi" not in rows
    assert rows["Salma Sheikh"]["slot"] == "9-11"  # The next suitable person gets the slot.


def test_the_schedule_is_still_built_when_the_judge_fails(office):
    def down(cases):
        raise ModelsFailed("down")
    office.cancel(1)
    office.set(2, "unconfirmed")
    rows = office.plan(judge=down)
    assert list(office.asked) == ["V2"]
    assert rows["Neha Joshi"]["status"] == "provisional" and rows["Rahul Mehta"]["status"] == "unconfirmed"


# --- What the person decides ---


def test_send_confirms_the_visit(office):
    office.set(1, "unconfirmed")
    row = office.plan(V1="send")["Anita Sharma"]
    assert (row["status"], row["reason"]) == ("confirmed", "Approved by a person. Earlier: No answer, tried twice.")


def test_remove_frees_the_slot_for_the_waiting_list(office):
    office.set(1, "unconfirmed")
    rows = office.plan(V1="remove")
    assert "Anita Sharma" not in rows and rows["Neha Joshi"]["slot"] == "9-11"
    assert office.left_out()["Anita Sharma"] == "removed"


def test_move_needs_the_customer_to_agree(office):
    office.cancel(1)
    office.set(2, "unconfirmed")
    row = office.plan(V2="move 9-11")["Rahul Mehta"]
    assert (row["slot"], row["status"]) == ("9-11", "provisional")


def test_move_to_a_full_slot_keeps_the_old_one_and_says_so(office):
    office.set(2, "unconfirmed")
    row = office.plan(V2="move 9-11")["Rahul Mehta"]
    assert (row["slot"], row["status"]) == ("11-1", "unconfirmed") and "Could not move to 9-11" in row["reason"]


def test_an_unknown_answer_counts_as_undecided(office):
    office.set(1, "unconfirmed")
    assert office.plan(V1="maybe")["Anita Sharma"]["status"] == "unconfirmed"


# --- Customers who asked for a full slot ---


def test_an_unsettled_customer_gets_the_slot_they_wanted_before_the_waiting_list(office):
    office.cancel(1)
    office.set(3, "unconfirmed", "No clear time.", wanted="9-11")
    rows = office.plan()
    assert (rows["Pooja Verma"]["slot"], rows["Pooja Verma"]["status"]) == ("9-11", "provisional")
    assert rows["Neha Joshi"]["slot"] == "2-4"  # Pooja's old slot


def test_a_confirmed_time_is_never_changed_for_an_old_wish(office):
    """An agreed time stands, and the freed slot goes to the waiting list."""
    office.cancel(1)
    office.set(3, "confirmed", "The customer agreed to 2-4.", wanted="9-11")
    rows = office.plan()
    assert (rows["Pooja Verma"]["slot"], rows["Pooja Verma"]["status"]) == ("2-4", "confirmed")
    assert rows["Neha Joshi"]["slot"] == "9-11"


def test_do_not_call_customers_are_not_moved(office):
    office.cancel(1)
    office.set(3, "unconfirmed", "Do not call.", wanted="9-11")
    office.pg.execute("UPDATE customers SET do_not_call = true WHERE id = 3")
    assert office.plan()["Pooja Verma"]["slot"] == "2-4"


# --- Interruptions ---


def test_a_stopped_review_continues_and_respects_calls_made_meanwhile(office):
    office.set(1, "unconfirmed")

    class Stopped(Exception):
        pass

    def stop(cases):
        raise Stopped

    with pytest.raises(Stopped):
        run_schedule(office.graph(), stop, run_id="r1")
    office.set(5, "unconfirmed", "The customer called back to say they are unsure.")

    run_schedule(office.graph(), lambda cases: {"V1": "send"}, run_id="r1")
    rows = office.rows()
    assert rows["Anita Sharma"]["status"] == "confirmed" and rows["Farhan Ali"]["status"] == "unconfirmed"


def test_the_judge_adds_nothing_when_a_rule_already_explains_the_case(office):
    office.set(1, "unconfirmed")
    office.ratings["V1"] = {"clear": False, "reason": "No fault described."}
    office.plan()
    assert office.asked["V1"]["why"] == "No answer, tried twice."


def test_the_judge_sees_what_was_said_but_not_the_keys_pressed(office):
    for turn, (kind, reply) in enumerate([("wrong_key", "7"), ("key", "1"), ("speech", "Water leak")], 1):
        postgres.save_response(office.pg, "c1", turn, 1, kind, reply)
    seen = {}

    def judge(cases):
        seen.update({c["id"]: c for c in cases})
        return office.judge(cases)

    office.plan(judge=judge)
    assert seen["V1"]["customer_said"] == ["Water leak"]


def test_a_schedule_survives_a_crash_at_every_single_save(office):
    office.cancel(1)
    office.set(2, "unconfirmed")
    expected = None
    for saves in range(100):
        office.pg.execute("SAVEPOINT before")
        office.saver = CrashingSaver()
        graph = office.graph()

        def plan():
            return run_schedule(graph, lambda cases: {"V2": "send"}, run_id="r1")

        office.saver.left = saves
        try:
            plan()
            crashed = False
        except Crash:
            crashed = True
        office.saver.left = None
        plan()
        rows = {name: (r["slot"], r["technician_id"], r["status"]) for name, r in office.rows().items()}
        expected = expected or rows
        assert rows == expected and rows["Rahul Mehta"][2] == "confirmed", f"after a crash at save {saves}"
        office.pg.execute("ROLLBACK TO before")
        if not crashed:
            break
    assert saves > 5 and not crashed
