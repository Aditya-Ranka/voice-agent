"""Every route through a call: a fake model, the real booking rules, and MongoDB in memory."""

from collections import defaultdict

import pytest
from conftest import Collection
from langgraph.checkpoint.memory import InMemorySaver

from voice_agent import call_graph, messages
from voice_agent.call_graph import MAX_TURNS, CallFailed, CallGraph, call_customer, run_call
from voice_agent.danger import mentions_danger
from voice_agent.models import ModelsFailed
from voice_agent.rag import Answer
from voice_agent.schemas import CustomerReply

EMPTY = {
    "intent": "other", "appliance": None, "problem": None, "landmark": None, "preferred_date": None,
    "preferred_slot": None, "part_of_day": None, "slot_is_vague": False, "is_urgent": False,
    "question": None, "do_not_call": False, "language": "english",
    "busy": "not_said", "confused": "not_said", "frustrated": "not_said",
}
SILENCE = None
DETAILS = {"problem": "leaking", "landmark": "Shiv temple"}


class Line:
    """The customer's side of a call: what they say, and what the model would hear in it."""

    def __init__(self, *replies):
        self.replies, self.heard_lines, self.extractions = list(replies), [], {}

    def __call__(self, agent_line):
        self.heard_lines.append(agent_line)
        reply = self.replies.pop(0)  # Running out means the agent asked more than expected.
        if isinstance(reply, dict):
            text = f"reply {len(self.heard_lines)}"
            self.extractions[text] = reply
            return text
        return reply

    def extract(self, question, text):
        found = self.extractions.get(text, {})
        if found == "fail":
            raise ModelsFailed("down")
        return CustomerReply(**{**EMPTY, **found})


class World:
    def __init__(self, pg):
        self.pg, self.mongo, self.saver = pg, defaultdict(Collection), InMemorySaver()
        self.answer = lambda question, language: Answer(None, complete=False)  # Tests replace this.

    def graph(self, line):
        return CallGraph(self.pg, self.mongo, line.extract, self.answer).compile(self.saver)

    def call(self, visit_id, *replies):
        self.line = Line(*replies)
        state = call_customer(self.graph(self.line), visit_id, self.line)
        assert self.line.replies == [], "the call ended before the customer had finished"
        return state

    def booking(self, visit_id):
        return self.pg.execute("SELECT slot, status FROM schedule WHERE visit_id = %s", (visit_id,)).fetchone()

    def visit(self, visit_id):
        return self.pg.execute("SELECT * FROM visits WHERE id = %s", (visit_id,)).fetchone()

    def kinds(self):
        return [r["kind"] for r in self.pg.execute("SELECT kind FROM call_responses ORDER BY call_id, turn")]

    def handoffs(self):
        return [(d["decision"], d["blocking"]) for d in self.mongo["decision_logs"].values() if d["sent_to_human"]]

    def free(self, visit_id):
        self.pg.execute("DELETE FROM schedule WHERE visit_id = %s", (visit_id,))


@pytest.fixture
def world(db):
    """Everyone has English on record here. The tests for Hindi are at the end."""
    db.execute("UPDATE customers SET language = 'english'")
    return World(db)


# --- The three menu choices ---


def test_confirm_collects_details(world):
    assert world.call(1, "1", DETAILS)["outcome"] == "confirmed"
    assert world.booking(1) == {"slot": "9-11", "status": "confirmed"}
    assert world.visit(1)["problem"] == "leaking" and world.visit(1)["landmark"] == "Shiv temple"
    assert world.handoffs() == []
    assert len(world.mongo["transcripts"]) == len(world.mongo["extractions"]) == 1


def test_cancel_frees_the_slot(world):
    assert world.call(1, "2")["outcome"] == "cancelled"
    assert world.booking(1) is None and world.visit(1)["status"] == "cancelled"


def test_reschedule_moves_to_an_open_slot(world):
    world.free(1)
    assert world.call(3, "3", {"preferred_slot": "9-11", **DETAILS})["outcome"] == "confirmed"
    assert "9 to 11 am" in world.line.heard_lines[1]  # It offered what was open.
    assert world.booking(3) == {"slot": "9-11", "status": "confirmed"}


def test_reschedule_to_another_day_goes_to_the_office(world):
    assert world.call(1, "3", {"preferred_date": "Sunday"}, {"preferred_slot": "2-4", **DETAILS})["outcome"] == "another_day"
    visit = world.visit(1)
    assert world.booking(1) is None
    assert (visit["status"], visit["wanted_day"], visit["wanted_slot"]) == ("another_day", "Sunday", "2-4")
    assert world.handoffs() == [("another_day", False)]


def test_spoken_menu_choice_works_like_a_key(world):
    assert world.call(1, {"intent": "confirm", **DETAILS})["outcome"] == "confirmed"


def test_missing_details_are_asked_for_once_more_then_noted(world):
    state = world.call(1, "1", {"problem": "leaking"}, {})
    assert state["outcome"] == "confirmed" and "Not given: landmark" in state["reason"]
    assert "landmark" in world.line.heard_lines[2] and "wrong with" not in world.line.heard_lines[2]


# --- The 8 test cases ---


def test_case_1_wrong_key_then_right_key(world):
    assert world.call(1, "7", "1", DETAILS)["outcome"] == "confirmed"
    assert world.kinds() == ["wrong_key", "key", "speech"]


def test_case_1_wrong_key_twice_goes_to_a_person(world):
    assert world.call(1, "7", "7")["outcome"] == "needs_human"
    assert world.booking(1) == {"slot": "9-11", "status": "unconfirmed"}
    assert world.handoffs() == [("needs_human", True)]


def test_case_2_no_answer_is_retried_once_then_goes_to_a_person(world):
    state = world.call(1, SILENCE, SILENCE)
    assert (state["outcome"], state["attempt"]) == ("no_answer", 2)
    assert world.kinds() == ["no_answer", "no_answer"]
    assert world.booking(1)["status"] == "unconfirmed"
    assert world.handoffs() == [("no_answer", True)]


def test_case_2_answering_the_second_call(world):
    assert world.call(1, SILENCE, "2")["outcome"] == "cancelled"
    assert world.handoffs() == []


def test_case_3_not_home_withdraws_the_confirmation(world):
    assert world.call(1, "1", {"intent": "not_home"}, "2")["outcome"] == "cancelled"
    assert "2 to cancel" in world.line.heard_lines[2]


def test_case_3_a_plain_yes_or_a_1_does_not_confirm_again(world):
    assert world.call(1, "1", {"intent": "not_home"}, {"intent": "confirm"}, "1")["outcome"] == "needs_human"
    assert world.booking(1)["status"] == "unconfirmed"


def test_case_3_hanging_up_undecided_goes_to_a_person(world):
    assert world.call(1, "1", {"intent": "not_home"}, SILENCE)["outcome"] == "needs_human"
    assert world.booking(1)["status"] == "unconfirmed"


def test_case_3_not_home_but_names_another_day(world):
    assert world.call(1, "1", {"intent": "not_home", "preferred_date": "Sunday", **DETAILS})["outcome"] == "another_day"


VAGUE = {"slot_is_vague": True, "part_of_day": "after_lunch"}


def test_case_4_vague_time_offers_only_open_afternoon_slots(world):
    world.free(1)  # 9-11 opens
    world.free(4)  # 4-6 opens
    assert world.call(2, "3", VAGUE, {"preferred_slot": "4-6", **DETAILS})["outcome"] == "confirmed"
    offer = world.line.heard_lines[2]
    assert "after lunch I can offer 4 to 6 pm." in offer and "9 to 11" not in offer
    assert world.booking(2) == {"slot": "4-6", "status": "confirmed"}


def test_case_4_still_vague_goes_to_a_person(world):
    assert world.call(1, "1", VAGUE, VAGUE)["outcome"] == "needs_human"
    assert "nothing else open tomorrow after lunch" in world.line.heard_lines[2]
    assert world.booking(1) == {"slot": "9-11", "status": "unconfirmed"}


def test_a_confirmed_time_survives_a_false_vague_flag(world):
    """Seen with the real model: details with no mention of time came back as vague."""
    assert world.call(1, "1", {"slot_is_vague": True, **DETAILS})["outcome"] == "confirmed"


def test_case_5_full_slot_is_noted_but_not_promised(world):
    assert world.call(1, "3", {"preferred_slot": "4-6", **DETAILS}, {"intent": "confirm"})["outcome"] == "confirmed"
    assert "full" in world.line.heard_lines[2] and "cannot promise" in world.line.heard_lines[2]
    assert world.booking(1) == {"slot": "9-11", "status": "confirmed"}
    assert world.visit(1)["wanted_slot"] == "4-6"


def test_case_6_danger_ends_the_call_and_alerts_a_person(world):
    state = world.call(1, "1", {"is_urgent": True, "problem": "burning smell"})
    assert state["outcome"] == "urgent" and "unplug" in state["say"]
    assert world.booking(1)["status"] == "unconfirmed"
    assert world.handoffs() == [("urgent", True)]


def test_case_6_keywords_catch_danger_the_model_missed(world):
    assert world.call(1, "1", "Fridge se jalne ki smell aa rahi hai")["outcome"] == "urgent"


def test_case_6_danger_is_handled_even_when_the_models_are_down(world):
    line = Line("there is smoke")
    line.extractions["there is smoke"] = "fail"
    assert run_call(world.graph(line), 1, line)["outcome"] == "urgent"


def test_case_7_unknown_question_is_passed_on_and_the_call_continues(world):
    question = {"intent": "question", "question": "How much will the repair cost?"}
    assert world.call(1, "1", question, DETAILS)["outcome"] == "confirmed"
    assert "passing your question" in world.line.heard_lines[2] and "landmark" in world.line.heard_lines[2]
    assert world.handoffs() == [("question_passed_on", False)]
    assert world.booking(1)["status"] == "confirmed"


def test_case_7_a_partial_answer_is_given_and_the_rest_passed_on(world):
    world.answer = lambda question, language: Answer("The visit fee is Rs 299.", complete=False, entries=["Visit fee"])
    assert world.call(1, "1", {"intent": "question", "question": "Repair cost?"}, DETAILS)["outcome"] == "confirmed"
    assert world.line.heard_lines[2].startswith("The visit fee is Rs 299. I do not know more than that")
    assert world.handoffs() == [("question_passed_on", False)]


def test_a_full_answer_needs_no_person(world):
    world.answer = lambda question, language: Answer("Cash, UPI or card.", complete=True, entries=["How can I pay?"])
    assert world.call(1, "1", {"intent": "question", "question": "How do I pay?"}, DETAILS)["outcome"] == "confirmed"
    assert world.line.heard_lines[2].startswith("Cash, UPI or card. Please tell me")
    assert world.handoffs() == []


def test_a_broken_faq_search_does_not_end_the_call(world):
    def broken(question, language):
        raise ConnectionError("Ollama is not running")
    world.answer = broken
    assert world.call(1, "1", {"intent": "question", "question": "How do I pay?"}, DETAILS)["outcome"] == "confirmed"
    assert world.handoffs() == [("question_passed_on", False)]


def test_case_7_a_question_at_the_menu_is_not_a_wrong_choice(world):
    question = {"intent": "question", "question": "Who is this?"}
    assert world.call(1, question, question, "1", DETAILS)["outcome"] == "confirmed"


@pytest.mark.parametrize("last, end", [
    ({"intent": "question", "question": "How do I pay?", **DETAILS}, "Your visit is confirmed"),
    ({"intent": "cancel", "question": "How do I pay?"}, "Your visit is cancelled"),
])
def test_a_question_in_the_last_reply_is_answered_before_the_goodbye(world, last, end):
    world.answer = lambda question, language: Answer("Cash, UPI or card.", complete=True, entries=["How can I pay?"])
    assert world.call(1, "1", last)["say"].startswith(f"Cash, UPI or card. {end}")


def test_case_8_do_not_call_blocks_every_later_call(world):
    assert world.call(1, {"do_not_call": True})["outcome"] == "do_not_call"
    assert world.booking(1)["status"] == "unconfirmed"
    assert world.call(1)["reason"].startswith("Not called")
    assert world.line.heard_lines == []


# --- Order of importance, limits and failures ---


def test_danger_comes_before_do_not_call_but_both_are_saved(world):
    assert world.call(1, {"is_urgent": True, "do_not_call": True})["outcome"] == "urgent"
    assert world.pg.execute("SELECT do_not_call FROM customers WHERE id = 1").fetchone()["do_not_call"]


def test_endless_questions_go_to_a_person(world):
    question = {"intent": "question", "question": "Why?"}
    assert world.call(1, *[question] * MAX_TURNS)["outcome"] == "needs_human"


def test_model_failure_is_saved_then_raised(world):
    line = Line("1", "my fridge leaks")
    line.extractions["my fridge leaks"] = "fail"
    with pytest.raises(CallFailed):
        run_call(world.graph(line), 1, line)
    assert world.handoffs() == [("failed", True)]
    assert world.booking(1)["status"] == "unconfirmed"


def test_a_cut_off_call_continues_without_repeating_anything(world):
    class Crash(Exception):
        pass

    def crash_on_second_turn(line):
        if "Press 1" in line:
            return "1"
        raise Crash

    first = Line()
    with pytest.raises(Crash):
        run_call(world.graph(first), 1, crash_on_second_turn, call_id="c1")

    second = Line(DETAILS)  # A new graph object, as after a restart.
    assert run_call(world.graph(second), 1, second, call_id="c1")["outcome"] == "confirmed"
    assert world.kinds() == ["key", "speech"]
    assert "Press 1" not in second.heard_lines[0]

    third = Line()  # A finished call is left alone.
    assert run_call(world.graph(third), 1, third, call_id="c1")["outcome"] == "confirmed"
    assert third.heard_lines == []


@pytest.mark.parametrize("text", [
    "burning smell from it", "it gave me a shock", "chingari nikalti hai", "haath lagao toh current lagta hai",
    "मिक्सर से धुआँ निकल रहा है", "गैस की बदबू आ रही है", "मशीन में आग लग गई",
])
def test_danger_words(text):
    assert mentions_danger(text)


@pytest.mark.parametrize("text", [
    "AC needs a gas refill", "machine se jal nikal raha hai", "Fridge se kharab khane ki badbu",
    "आगे वाली गली में", "बिजली नहीं है", "जल्दी आइए",
])
def test_ordinary_words_are_not_danger(text):
    assert not mentions_danger(text)


# --- The language the agent speaks ---


@pytest.fixture
def hindi_world(db):
    db.execute("UPDATE customers SET language = 'hindi'")
    return World(db)


def speaks_hindi(text):
    return any("\u0900" <= letter <= "\u097f" for letter in text)


def test_the_call_opens_in_the_language_on_record(db):
    customers = db.execute("SELECT id, language FROM customers WHERE id <= 10").fetchall()
    assert {row["language"] for row in customers} == {"hindi", "english"}
    for row in customers:
        world = World(db)
        world.call(row["id"], "2")
        assert speaks_hindi(world.line.heard_lines[0]) == (row["language"] == "hindi")
    assert "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule." == messages.English.MENU


def test_a_whole_call_in_hindi(hindi_world):
    state = hindi_world.call(1, "7", "1", {**DETAILS, "language": "hindi"})
    assert all(speaks_hindi(line) for line in [*hindi_world.line.heard_lines, state["say"]])
    assert state["outcome"] == "confirmed" and not speaks_hindi(state["reason"])  # The office reads English.


def next_language(now, reply, **heard):
    return call_graph.next_language({"language": now}, reply, CustomerReply(**{**EMPTY, **heard}))


@pytest.mark.parametrize("now, reply, heard, then", [
    ("english", "theek hai", {"language": "hinglish"}, "hindi"),
    ("english", "हाँ", {"language": "hindi"}, "hindi"),
    ("english", "ओके", {"language": "english"}, "english"),  # English, written in Hindi letters.
    ("hindi", "OK", {}, "hindi"),
    ("hindi", "yes, please confirm", {}, "hindi"),
    ("hindi", "I will not be home", {}, "english"),
    ("hindi", "there is smoke", {"is_urgent": True}, "english"),
    ("hindi", "there is smoke", {}, "english"),  # Only the keyword check saw the danger.
])
def test_the_agent_follows_the_customers_language(now, reply, heard, then):
    assert next_language(now, reply, **heard) == then


def test_the_change_is_heard_in_the_very_next_line_and_can_go_back(world):
    hindi = {"problem": "leaking", "language": "hinglish"}
    state = world.call(1, "1", hindi, "please come near the Shiv temple")
    assert [speaks_hindi(line) for line in world.line.heard_lines] == [False, False, True]
    assert not speaks_hindi(state["say"])


def test_danger_advice_comes_in_the_language_of_the_report(world):
    state = world.call(1, "1", {"is_urgent": True, "language": "hindi"})
    assert state["say"] == messages.Hindi.DANGER


def test_with_the_models_down_hindi_script_still_gets_hindi_advice(world):
    line = Line("धुआँ निकल रहा है")
    line.extractions["धुआँ निकल रहा है"] = "fail"
    assert run_call(world.graph(line), 1, line)["say"] == messages.Hindi.DANGER


def test_a_failed_call_ends_in_the_right_language(hindi_world):
    line = Line("mera fridge")
    line.extractions["mera fridge"] = "fail"
    with pytest.raises(CallFailed) as failure:
        run_call(hindi_world.graph(line), 1, line)
    assert failure.value.say == messages.Hindi.FAILED


def test_answers_are_asked_for_in_the_language_of_the_question(world):
    asked = []
    world.answer = lambda question, language: asked.append(language) or Answer("ok", complete=True)
    world.call(1, {"intent": "question", "question": "Fee?", "language": "hinglish"}, "2")
    assert asked == ["hindi"]


def test_a_call_saved_before_this_feature_continues_in_english():
    assert call_graph.lines_for({"say": "Hello"}) is messages.English
