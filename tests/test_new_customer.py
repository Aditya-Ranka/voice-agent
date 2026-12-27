"""A new customer's first call: the booking rules first, then the call itself."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
import test_call_graph as call_tests
from conftest import Collection, Crash, CrashingSaver, seeded_schema
from psycopg import errors
from test_schedule_graph import Office

from voice_agent.call_graph import CallFailed, CallGraph, call_customer, run_call
from voice_agent.db import postgres
from voice_agent.models import ModelsFailed
from voice_agent.rag import Answer
from voice_agent.schemas import NewCustomerReply

ROHAN = {"name": "Rohan Kapoor", "language": "english", "address": "14 MG Road", "appliance": "washing machine",
         "problem": "leaking", "landmark": "Shiv temple", "slot": "4-6", "wanted_day": None, "wanted_slot": None}


def count(db, table):
    return db.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]


def save(db, enquiry, **changes):
    return postgres.save_new_customer(db, enquiry, postgres.tomorrow(), **ROHAN | changes)


@pytest.fixture
def demo(db):
    """The demo data: 9 visits, so Imran's 4-6 is free."""
    postgres.seed(db, reset=True, demo=True)
    return db


# --- The booking rules ---


def test_the_demo_data_has_one_free_slot(demo):
    assert count(demo, "visits") == count(demo, "schedule") == 9 and count(demo, "waiting_list") == 4
    free = {a: postgres.slots_for(demo, a, postgres.tomorrow()) for a in
            ("washing machine", "geyser", "microwave", "refrigerator", "air conditioner", "water purifier")}
    assert free == {"washing machine": ["4-6"], "geyser": ["4-6"], "microwave": ["4-6"],
                    "refrigerator": [], "air conditioner": [], "water purifier": []}
    assert postgres.is_repaired(demo, "refrigerator") and not postgres.is_repaired(demo, "water purifier")


def test_a_new_customer_becomes_the_tenth_visit_and_is_saved_once(demo):
    enquiry = postgres.new_enquiry(demo)
    saved = save(demo, enquiry)
    assert save(demo, enquiry, name="Someone else") == saved and saved["status"] == "booked"
    assert count(demo, "visits") == count(demo, "schedule") == 10 and count(demo, "customers") == 14
    booking = postgres.load_booking(demo, saved["visit_id"])
    assert booking == {"customer_id": saved["customer_id"], "name": "Rohan Kapoor", "language": "english",
                       "do_not_call": False, "appliance": "washing machine", "problem": "leaking",
                       "landmark": "Shiv temple", "slot": "4-6"}


def test_a_taken_slot_saves_nothing(demo):
    first, second = postgres.new_enquiry(demo), postgres.new_enquiry(demo)
    assert save(demo, first) and save(demo, second) is None
    assert count(demo, "customers") == 14 and postgres.load_enquiry(demo, second)["status"] == "open"
    assert save(demo, second, slot=None)["status"] == "waiting" and count(demo, "waiting_list") == 5


def test_another_day_makes_a_visit_without_a_booking(demo):
    saved = save(demo, postgres.new_enquiry(demo), slot=None, wanted_day="Sunday", wanted_slot="2-4")
    visit = demo.execute("SELECT * FROM visits WHERE id = %s", (saved["visit_id"],)).fetchone()
    assert (visit["status"], visit["wanted_day"], visit["wanted_slot"]) == ("another_day", "Sunday", "2-4")
    assert count(demo, "schedule") == 9 and count(demo, "waiting_list") == 4


def test_a_reply_belongs_to_a_visit_or_an_enquiry(demo):
    enquiry = postgres.new_enquiry(demo)
    postgres.save_response(demo, "c1", 1, None, "speech", "hello", enquiry)
    for visit, asked in ((None, None), (1, enquiry)):
        with pytest.raises(errors.CheckViolation), demo.transaction():
            postgres.save_response(demo, "c2", 1, visit, "speech", "hello", asked)


def test_two_new_customers_racing_for_the_last_slot_have_one_winner():
    with seeded_schema() as name:
        with postgres.connect(name) as conn:
            postgres.seed(conn, reset=True, demo=True)
            enquiries = [postgres.new_enquiry(conn), postgres.new_enquiry(conn)]
        start = Barrier(2, timeout=30)

        def book(enquiry):
            with postgres.connect(name, autocommit=True) as conn:
                start.wait()
                return save(conn, enquiry) is not None

        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(book, enquiries)) == [False, True]
        with postgres.connect(name) as conn:
            assert count(conn, "schedule") == 10 and count(conn, "customers") == 14


# --- The first call, with a fake model ---

EMPTY = call_tests.EMPTY | {"name": None, "address": None}
WHO = {"name": "Rohan Kapoor", "appliance": "Washing Machine"}
WHERE = {"problem": "leaking water", "address": "14 MG Road", "landmark": "Shiv temple"}
YES = {"intent": "confirm"}


class World(call_tests.World):
    def graph(self, line):
        def extract_new(question, text):
            found = line.extractions.get(text, {})
            if found == "fail":
                raise ModelsFailed("down")
            return NewCustomerReply(**EMPTY | found)

        return CallGraph(self.pg, self.mongo, line.extract, self.answer, extract_new).compile(self.saver)

    def first_call(self, *replies):
        self.enquiry = postgres.new_enquiry(self.pg)
        self.line = call_tests.Line(*replies)
        self.line.extractions["broken"] = "fail"
        state = call_customer(self.graph(self.line), None, self.line, enquiry_id=self.enquiry)
        assert self.line.replies == [], "the call ended before the customer had finished"
        return state

    def said(self):
        return self.line.heard_lines

    def status(self):
        return postgres.load_enquiry(self.pg, self.enquiry)["status"]

    def customer(self):
        return self.pg.execute("SELECT * FROM customers WHERE id > 14 OR phone LIKE '+91000009%'").fetchone()

    def nothing_saved(self):
        return self.customer() is None and count(self.pg, "schedule") == 9 and count(self.pg, "waiting_list") == 4


@pytest.fixture
def world(demo):
    return World(demo)


def test_the_whole_demo_with_the_call_back(world):
    state = world.first_call(WHO, WHERE, {"preferred_slot": "4-6"}, "1")
    greeting, where, when, check = world.said()
    assert "may I have your name, and which appliance" in greeting.replace("May", "may")
    assert where.startswith("Thank you, Rohan Kapoor.") and "washing machine" in where and "address" in where
    assert "4 to 6 pm" in when
    for detail in ("Rohan Kapoor", "washing machine", "leaking water", "14 MG Road", "near Shiv temple", "tomorrow", "4 to 6 pm"):
        assert detail in check
    assert state["outcome"] == "booked" and "booked for tomorrow, 4 to 6 pm" in state["say"]
    assert world.handoffs() == [] and world.status() == "booked"
    assert world.customer()["phone"].startswith("+91000009") and world.customer()["language"] == "english"
    assert world.booking(state["visit_id"]) == {"slot": "4-6", "status": "booked"}
    [transcript] = world.mongo["transcripts"].values()
    assert transcript["enquiry_id"] == world.enquiry

    back = world.call(state["visit_id"], "1")  # The normal call. It asks for nothing it knows already.
    assert "Hello Rohan Kapoor" in world.line.heard_lines[0] and back["outcome"] == "confirmed"
    assert world.booking(state["visit_id"]) == {"slot": "4-6", "status": "confirmed"}


def test_everything_in_one_reply_goes_straight_to_the_read_back(world):
    assert world.first_call(WHO | WHERE | {"preferred_slot": "4-6"}, YES)["outcome"] == "booked"
    assert len(world.said()) == 2


def test_details_in_another_order_are_not_asked_again(world):
    assert world.first_call(WHERE | {"preferred_slot": "4-6"}, WHO, "1")["outcome"] == "booked"
    assert world.said()[1].startswith("May I have your name, and which appliance")


def test_yes_takes_the_only_time_offered(world):
    assert world.first_call(WHO, WHERE, YES, "1")["outcome"] == "booked"


@pytest.mark.parametrize("change, spoken", [({"name": "Rohit Kapoor"}, "Rohit Kapoor"), ({"address": "15 MG Road"}, "15 MG Road"),
                                            ({"problem": "makes a noise"}, "makes a noise"), ({"appliance": "geyser"}, "geyser")])
@pytest.mark.parametrize("intent", ["other", "confirm"])  # "Yes, but it is Rohit" is not a yes to the old name.
def test_a_correction_is_read_back_again(world, change, spoken, intent):
    state = world.first_call(WHO, WHERE, YES, change | {"intent": intent}, "1")
    assert state["outcome"] == "booked" and "Let me check" in world.said()[4] and spoken in world.said()[4]
    visit = world.visit(state["visit_id"])
    assert spoken in (world.customer()["name"], world.customer()["address"], visit["problem"], visit["appliance"])


@pytest.mark.parametrize("replies, reason", [
    (({}, {}), "no name or appliance"), (({"appliance": "geyser"}, {}), "no name"), (({"name": "Rohan"}, {}), "no appliance"),
    ((WHO, {"problem": "leaking"}, {}), "no address"), ((WHO, WHERE, {}, {}), "no clear time"),
    ((WHO, WHERE, YES, {}, {}), "not agreed"), ((WHO, WHERE, YES, "7", "7"), "not agreed"),
])
def test_what_is_missing_after_two_tries_goes_to_a_person(world, replies, reason):
    state = world.first_call(*replies)
    assert state["outcome"] == "needs_human" and reason in state["reason"] and "Nothing is booked" in state["say"]
    assert world.nothing_saved() and world.handoffs() == [("needs_human", True)] and world.status() == "open"


def test_an_unknown_problem_does_not_stop_the_booking(world):
    state = world.first_call(WHO, {"address": "14 MG Road"}, {}, YES, "1")
    assert state["outcome"] == "booked" and world.visit(state["visit_id"])["problem"] is None


@pytest.mark.parametrize("vague", ["not working", "isn't working", "It is not working.", "broken"])
def test_not_working_is_no_answer_to_what_is_wrong(world, vague):
    assert world.first_call(WHO | {"problem": vague}, WHERE, YES, "1")["outcome"] == "booked"
    assert "What is wrong with the washing machine" in world.said()[1]


def test_a_yes_that_repeats_the_details_is_a_yes(world):
    """The model sometimes copies the details from the agent's line into its JSON."""
    echo = WHO | WHERE | {"landmark": "near Shiv temple", "preferred_slot": "4-6", "preferred_date": "tomorrow"}
    assert world.first_call(WHO, WHERE | {"landmark": "near the Shiv temple"}, YES, YES | echo)["outcome"] == "booked"
    assert "near Shiv temple" in world.said()[3]


def test_no_free_time_leads_to_the_waiting_list(world):
    state = world.first_call(WHO | {"appliance": "fridge"}, WHERE, YES, "1")
    assert "Tomorrow is full for a refrigerator repair" in world.said()[2] and "waiting list" in world.said()[3]
    assert state["outcome"] == "waiting_list" and state["visit_id"] is None and world.status() == "waiting"
    waiting = postgres.load_waiting(world.pg, postgres.tomorrow())
    assert len(waiting) == 5 and waiting[-1]["name"] == "Rohan Kapoor"  # Behind everyone who waited longer.


def test_an_appliance_nobody_repairs_is_never_promised_a_time(world):
    state = world.first_call(WHO | {"appliance": "water purifier"}, WHERE, "1")
    assert state["outcome"] == "waiting_list" and not any("I can offer" in line for line in world.said())


def test_another_day_is_passed_to_the_office(world):
    state = world.first_call(WHO, WHERE, {"preferred_date": "Sunday"}, "1")
    assert "Sunday" in world.said()[3] and state["outcome"] == "another_day" and "Sunday" in state["say"]
    assert world.visit(state["visit_id"])["wanted_day"] == "Sunday" and world.booking(state["visit_id"]) is None
    assert world.handoffs() and count(world.pg, "schedule") == 9


def test_a_time_that_is_full(world):
    assert world.first_call(WHO, WHERE, {"preferred_slot": "9-11"}, {"preferred_slot": "4-6"}, "1")["outcome"] == "booked"
    assert "9 to 11 am is full" in world.said()[3] and "4 to 6 pm" in world.said()[3]


def test_a_time_taken_during_the_read_back(world):
    def taken_meanwhile(line):
        reply = next(replies)
        if "Let me check" in line and count(world.pg, "schedule") == 9:
            save(world.pg, postgres.new_enquiry(world.pg), name="Faster")
        world.line.heard_lines.append(line)
        return reply

    world.line = call_tests.Line()
    world.line.extractions = {"who": WHO, "where": WHERE, "yes": YES}
    replies = iter(["who", "where", "yes", "1", "yes", "1"])
    enquiry = postgres.new_enquiry(world.pg)
    state = call_customer(world.graph(world.line), None, taken_meanwhile, enquiry_id=enquiry)
    assert "Tomorrow is full" in world.said()[4] and state["outcome"] == "waiting_list"
    assert count(world.pg, "schedule") == 10 and count(world.pg, "customers") == 15


# --- What comes first in every call ---


@pytest.mark.parametrize("before", [(), (WHO,), (WHO, WHERE, YES)])
def test_danger_do_not_call_and_silence_make_no_profile(world, before):
    for last, outcome, status in (({"is_urgent": True}, "urgent", "open"), ({"do_not_call": True}, "do_not_call", "closed"),
                                  ({"intent": "cancel"}, "cancelled", "closed"), ("broken", "failed", "open")):
        if last == "broken":
            with pytest.raises(CallFailed):
                world.first_call(*before, last)
        else:
            assert world.first_call(*before, last)["outcome"] == outcome
        assert world.nothing_saved() and world.status() == status
    silent = (None,) if before else (None, None)  # Nobody at all is tried twice.
    assert world.first_call(*before, *silent)["outcome"] == ("needs_human" if before else "no_answer")
    assert world.nothing_saved()


def test_a_closed_enquiry_is_not_called(world):
    world.first_call({"do_not_call": True})
    again = call_customer(world.graph(world.line), None, world.line, enquiry_id=world.enquiry)
    assert again["outcome"] == "do_not_call" and again["turn"] == 0


def test_a_question_is_answered_and_the_call_goes_on(world):
    world.answer = lambda question, language: Answer("The visit fee is Rs 299.", complete=True, entries=["Visit fee"])
    asks = {"intent": "question", "question": "How much is it?"}
    assert world.first_call(asks, WHO, asks, WHERE, YES, asks, "1")["outcome"] == "booked"
    assert "Rs 299" in world.said()[1] and "Rs 299" in world.said()[6] and "Press 1" in world.said()[6]


def test_it_follows_the_customer_into_hindi_and_saves_that(world):
    hindi = {"language": "hindi"}
    state = world.first_call(WHO | hindi, WHERE | hindi, YES | hindi, "1")
    assert world.said()[0].startswith("Hello") and "आपका पता क्या है" in world.said()[1] and "एक बार check" in world.said()[3]
    assert "book हो गई है" in state["say"] and world.customer()["language"] == "hindi"
    world.call(state["visit_id"], "1")
    assert world.line.heard_lines[0].startswith("नमस्ते Rohan Kapoor")


def test_a_confused_customer_is_asked_one_thing_at_a_time(world):
    assert world.first_call({"confused": "yes"}, {"name": "Rohan"}, {"appliance": "geyser"}, {"problem": "cold"},
                            {"address": "14 MG Road"}, YES, "1")["outcome"] == "booked"
    assert all(line.count("?") <= 1 for line in world.said()) and ", and " not in world.said()[1]


def test_a_crash_at_any_save_makes_one_customer(world):
    """The program dies after every possible save in turn, then a new one continues the call."""
    for left in range(200):
        world.pg.execute("SAVEPOINT before")
        world.saver, world.mongo = CrashingSaver(), defaultdict(Collection)
        enquiry = postgres.new_enquiry(world.pg)
        texts = {"who": WHO, "where": WHERE, "time": YES}

        def customer(line):
            return ("who" if "your name" in line else "where" if "your address" in line
                    else "time" if "I can offer" in line else "1")

        def go():
            line = call_tests.Line()
            line.extractions = texts
            return run_call(world.graph(line), None, customer, call_id="c1", enquiry_id=enquiry)

        world.saver.left, crashed = left, False
        try:
            state = go()
        except Crash:
            crashed, world.saver.left = True, None
            state = go()
        assert state["outcome"] == "booked", f"after {left} saves: {state['reason']}"
        assert count(world.pg, "customers") == 14 and count(world.pg, "schedule") == 10
        assert world.kinds() == ["speech", "speech", "speech", "key"]
        world.pg.execute("ROLLBACK TO before")
        if not crashed:
            return
    raise AssertionError("the call never finished without a crash")


def test_the_new_customer_is_the_tenth_visit_in_the_schedule(world):
    state = world.first_call(WHO, WHERE, YES, "1")
    world.call(state["visit_id"], "1")
    office = Office(world.pg)
    rows = office.plan()
    assert len(rows) == 10 and rows["Rohan Kapoor"]["slot"] == "4-6" and rows["Rohan Kapoor"]["status"] == "confirmed"
    assert len(postgres.load_waiting(world.pg, postgres.tomorrow())) == 4
