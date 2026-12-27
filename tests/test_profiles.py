"""The agent adapts how it asks to the customer, but never what happens to the visit."""

import itertools

import pytest
from conftest import Crash, CrashingSaver
from test_call_graph import DETAILS, EMPTY, SILENCE, Line, World

from voice_agent import call_graph, profiles
from voice_agent.call_graph import MAX_TURNS, run_call
from voice_agent.messages import EXAMPLES, English, EnglishShort, EnglishSimple, HindiSimple, without_examples
from voice_agent.profiles import SENTENCES, describe
from voice_agent.prompts import EXTRACT_REPLY
from voice_agent.rag import Answer
from voice_agent.schemas import FLAGS, CustomerReply

LOST = {"confused": "yes"}
BUSY = {"busy": "yes"}
ANGRY = {"frustrated": "yes"}
KEEP_TALKING = {"intent": "question", "question": "Fee?"}  # Asks something, so the call goes on.
COMBINATIONS = [dict(zip(FLAGS, on)) for on in itertools.product([False, True], repeat=3)]


@pytest.fixture
def world(db):
    db.execute("UPDATE customers SET language = 'english'")
    return World(db)


def profiles_after_each_reply(world, *replies):
    """Plays a call and returns the flags that were on after each reply, and what was acknowledged."""
    seen = []
    real = call_graph.CallGraph.understand

    def understand(self, state):
        update = real(self, state)
        now = state | update
        seen.append(({flag for flag in FLAGS if now["profile"][flag]}, now["acknowledgement"]))
        return update

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(call_graph.CallGraph, "understand", understand)
        world.call(1, *replies)
    return [on for on, _ in seen], [noticed for _, noticed in seen]


# --- yes, no and not_said, over several turns of a real call ---


@pytest.mark.parametrize("flag", FLAGS)
@pytest.mark.parametrize("said, on, noticed_at", [
    (["not_said", "not_said"], [False, False], []),
    (["yes", "not_said", "not_said"], [True, True, True], [0]),
    (["yes", "yes"], [True, True], [0]),
    (["yes", "no", "not_said"], [True, False, False], [0]),
    (["no", "yes"], [False, True], [1]),
    (["yes", "no", "yes"], [True, False, True], [0, 2]),
])
def test_what_each_word_does(world, flag, said, on, noticed_at):
    replies = [KEEP_TALKING | {flag: word} for word in said]
    flags, noticed = profiles_after_each_reply(world, *replies, "2")
    assert flags == [{flag} if value else set() for value in [*on, on[-1]]]  # Pressing 2 changes nothing.
    assert [turn for turn, names in enumerate(noticed) if names] == noticed_at
    line = English.NOTICED[flag]
    assert [turn - 1 for turn, text in enumerate(world.line.heard_lines) if line in text] == noticed_at


@pytest.mark.parametrize("flag", FLAGS)
def test_keys_and_silence_keep_the_profile(world, flag):
    flags, noticed = profiles_after_each_reply(world, KEEP_TALKING | {flag: "yes"}, "1", SILENCE)
    assert flags == [{flag}] * 3 and [bool(names) for names in noticed] == [True, False, False]


def test_flags_are_independent_and_confused_wins(world):
    flags, noticed = profiles_after_each_reply(
        world, KEEP_TALKING | BUSY, KEEP_TALKING | LOST, KEEP_TALKING | {"confused": "no"},
        KEEP_TALKING | {"busy": "no", "frustrated": "yes"}, "2")
    assert flags == [{"busy"}, {"busy", "confused"}, {"busy"}, {"frustrated"}, {"frustrated"}]
    assert noticed == [["busy"], ["confused"], [], ["frustrated"], []]
    _, busy, both, busy_again, normal = world.line.heard_lines
    assert EnglishShort.MENU in busy and EnglishSimple.MENU in both
    assert EnglishShort.MENU in busy_again and English.MENU in normal


def test_busy_and_confused_in_one_reply_acknowledges_only_confused(world):
    _, noticed = profiles_after_each_reply(world, KEEP_TALKING | BUSY | LOST | ANGRY, "2")
    assert noticed[0] == ["frustrated", "confused"]


def test_every_call_starts_with_a_fresh_profile(world):
    assert world.call(1, BUSY | ANGRY | DETAILS, SILENCE)["profile"]["busy"]
    assert not any(world.call(2, "2")["profile"].values())


# --- Confused: one simple question at a time ---


def asks(line):
    """Which of the three things a line asks for."""
    signs = {"time": ("Let us choose a time",), "problem": ("What is wrong",), "landmark": ("Which well-known place",)}
    return [name for name, texts in signs.items() if any(text in line for text in texts)]


def test_a_confused_customer_gets_one_question_at_a_time(world):
    world.free(1)
    state = world.call(3, LOST, "3", {"preferred_slot": "9-11"}, {"problem": "leaking"}, {"landmark": "temple"})
    assert [asks(line) for line in world.line.heard_lines] == [[], [], ["time"], ["problem"], ["landmark"]]
    assert state["outcome"] == "confirmed" and state["say"] == EnglishSimple.confirmed("9-11")


def test_details_given_early_are_not_asked_for_again(world):
    world.free(1)
    world.call(3, LOST, "3", {"landmark": "temple"}, {"preferred_slot": "9-11"}, {"problem": "leaking"})
    assert [asks(line) for line in world.line.heard_lines[2:]] == [["time"], ["time"], ["problem"]]


def test_each_detail_is_still_asked_for_at_most_twice(world):
    state = world.call(1, KEEP_TALKING | LOST, "1", {}, {}, {}, {})
    assert [asks(line) for line in world.line.heard_lines[2:]] == [["problem"]] * 2 + [["landmark"]] * 2
    assert state["outcome"] == "confirmed" and "Not given: problem, landmark" in state["reason"]


def test_once_it_is_clear_the_rest_is_asked_together(world):
    world.call(1, KEEP_TALKING | LOST, "1", {"confused": "no"}, DETAILS)
    assert asks(world.line.heard_lines[2]) == ["problem"]
    assert world.line.heard_lines[3] == English.ask_details(["problem", "landmark"])


# --- The one extra chance ---


@pytest.mark.parametrize("words, outcome", [(LOST, "confirmed"), (BUSY, "needs_human"), (ANGRY, "needs_human")])
def test_only_confusion_earns_one_more_try_at_the_menu(world, words, outcome):
    replies = [words, {}, "1", DETAILS] if outcome == "confirmed" else [words, {}]
    assert world.call(1, *replies)["outcome"] == outcome


def test_the_extra_chance_comes_once_per_call(world):
    assert world.call(1, LOST, LOST, LOST)["outcome"] == "needs_human"


def test_a_chance_used_at_the_menu_is_gone_later(world):
    state = world.call(1, LOST, "1", LOST, {}, {"landmark": "temple"})
    assert [asks(line) for line in world.line.heard_lines[2:]] == [["problem"], ["problem"], ["landmark"]]
    assert "Not given: problem" in state["reason"]


def test_an_extra_try_for_the_time(world):
    assert world.call(1, "3", LOST, {}, {"intent": "confirm", **DETAILS})["outcome"] == "confirmed"


def test_undecided_is_not_confused(world):
    """Case 4 must reach a person at the same turn, even if the model labels both replies as confused."""
    vague = {"slot_is_vague": True, "part_of_day": "after_lunch"}
    assert world.call(1, "3", vague | LOST, LOST)["outcome"] == "needs_human"


@pytest.mark.parametrize("words", [BUSY, ANGRY])
def test_no_extra_try_for_the_time_without_confusion(world, words):
    assert world.call(1, "3", words, words)["outcome"] == "needs_human"


def test_an_extra_try_for_a_detail(world):
    world.call(1, "1", LOST, LOST, {}, {"landmark": "temple"})
    # Asked with the first line, once more for free, and once more as always.
    assert [asks(line) for line in world.line.heard_lines[2:]] == [["problem"], ["problem"], ["landmark"]]


def test_what_do_you_mean_cannot_go_on_for_ever(world):
    lost = {"intent": "question", "question": None, **LOST}
    assert world.call(1, lost, lost, lost)["outcome"] == "needs_human"


def test_a_real_question_from_a_confused_customer_is_still_answered(world):
    asked = KEEP_TALKING | LOST
    assert world.call(1, *[asked] * MAX_TURNS)["outcome"] == "needs_human"
    assert len(world.line.heard_lines) == MAX_TURNS


# --- Acknowledgement, answer and question are separate ---


def test_acknowledgement_then_answer_then_question_each_once(world):
    world.answer = lambda question, language: Answer("The visit fee is Rs 299.", complete=True, entries=["Visit fee"])
    world.call(1, KEEP_TALKING | ANGRY | BUSY, "7", "2")
    noticed = f"{English.NOTICED['frustrated']} {English.NOTICED['busy']}"
    assert world.line.heard_lines[1] == f"{noticed} The visit fee is Rs 299. {EnglishShort.MENU}"
    assert world.line.heard_lines[2] == f"{English.STILL_NOT_UNDERSTOOD} {EnglishShort.MENU}"


def test_the_end_has_one_apology_then_the_answer(world):
    world.answer = lambda question, language: Answer("Cash, UPI or card.", complete=True, entries=["How can I pay?"])
    last = KEEP_TALKING | DETAILS
    assert world.call(1, "1", last | ANGRY | BUSY)["say"] == (
        f"{English.NOTICED['frustrated']} Cash, UPI or card. {EnglishShort.confirmed('9-11')}")
    assert world.call(2, "1", ANGRY, last)["say"] == (
        f"{English.SORRY_AGAIN} Cash, UPI or card. {English.confirmed(world.booking(2)['slot'])}")


# --- A mood that sounds like a question ---


@pytest.mark.parametrize("words", [BUSY, LOST, ANGRY])
def test_a_mood_the_faq_cannot_answer_goes_only_to_the_office(world, words):
    """"Can you make this fast?" is heard as busy, and as a question."""
    world.call(1, KEEP_TALKING | words, "2")
    [flag] = words
    assert world.line.heard_lines[1].startswith(English.NOTICED[flag])
    assert English.NO_ANSWER_KNOWN not in world.line.heard_lines[1]
    assert world.handoffs() == [("question_passed_on", False)]


def test_a_later_question_without_a_mood_is_still_passed_on_aloud(world):
    world.call(1, KEEP_TALKING | BUSY, KEEP_TALKING, KEEP_TALKING | {"busy": "no"}, "2")
    assert [English.NO_ANSWER_KNOWN in line for line in world.line.heard_lines] == [False, False, True, True]


def test_whatever_the_faq_does_know_is_said_despite_the_mood(world):
    world.answer = lambda question, language: Answer("The visit fee is Rs 299.", complete=False, entries=["Visit fee"])
    world.call(1, KEEP_TALKING | BUSY, "2")
    assert f"The visit fee is Rs 299. {English.REST_NOT_KNOWN}" in world.line.heard_lines[1]


def test_a_broken_faq_search_is_said_despite_the_mood(world):
    def broken(question, language):
        raise ConnectionError("Ollama is not running")
    world.answer = broken  # The question may have been a real one.
    world.call(1, KEEP_TALKING | BUSY, "2")
    assert English.NO_ANSWER_KNOWN in world.line.heard_lines[1]


# --- Danger, "do not call" and failures ---


@pytest.mark.parametrize("profile", COMBINATIONS)
def test_safety_lines_are_the_same_for_everyone(world, profile):
    words = {flag: "yes" for flag in FLAGS if profile[flag]}
    assert world.call(1, words | {"is_urgent": True, "do_not_call": True})["say"] == English.DANGER
    assert world.call(2, words | {"do_not_call": True})["say"] == English.DO_NOT_CALL


# --- The agent's own examples ---


def test_the_customer_hears_the_examples_but_the_model_never_sees_them(world):
    shown = []

    def fake_ask(job, schema, prompt):
        shown.append(prompt[1][1])
        return world.line.extract("", prompt[1][1].split("Customer replied: ")[1])

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(call_graph, "ask", fake_ask)
        for language in ("english", "hindi"):
            world.pg.execute("UPDATE customers SET language = %s", (language,))
            visit = 1 if language == "english" else 2
            spoken_in = {"language": "english" if language == "english" else "hinglish"}
            world.line = line = Line(LOST | spoken_in, "1", spoken_in, {"problem": "x"} | spoken_in, {"landmark": "y"} | spoken_in)
            graph = call_graph.CallGraph(world.pg, world.mongo, answer=world.answer).compile(world.saver)
            assert run_call(graph, visit, line)["outcome"] == "confirmed"
            simple = EnglishSimple if language == "english" else HindiSimple
            for example in simple.EXAMPLE.values():
                assert any(example in heard for heard in line.heard_lines)
    assert shown and not any(example in text for text in shown for example in EXAMPLES)
    assert any("Which well-known place is near your home?" in text for text in shown)


def test_removing_the_examples_leaves_the_question():
    for simple in (EnglishSimple, HindiSimple):
        line = simple.ask_details(["landmark"])
        assert without_examples(line) and simple.EXAMPLE["landmark"] not in without_examples(line)
    assert without_examples(English.MENU) == English.MENU


def test_the_intended_difference_a_confused_customer_who_becomes_clear(world):
    assert world.call(1, {}, {})["outcome"] == "needs_human"
    assert world.call(2, LOST, {}, "1", DETAILS)["outcome"] == "confirmed"


# --- Calls saved before this feature, and the detection sentences ---


def test_a_call_saved_before_this_feature_continues(world):
    line = Line(LOST, DETAILS)
    graph = world.graph(line)
    config = {"configurable": {"thread_id": "old"}}
    old = {"call_id": "old", "visit_id": 1, "attempt": 1, "customer": "Anita", "appliance": "geyser", "slot": "9-11",
           "language": "english", "stage": "details", "decision": "confirm", "time_settled": True, "turn": 1,
           "menu_misses": 0, "time_misses": 0, "detail_asks": 1, "say": "Please tell me", "not_home": False}
    graph.update_state(config, old, as_node="detail_agent")
    state = run_call(graph, 1, line, call_id="old")
    assert state["outcome"] == "confirmed" and state["profile"]["confused"]


def test_the_detection_sentences_are_not_in_the_prompt():
    prompt = EXTRACT_REPLY.lower()
    for sentence in SENTENCES:
        if len(sentence.said.split()) > 1:
            assert sentence.said.lower().strip(" .!?") not in prompt
    for flag in FLAGS:
        assert {"yes", "no"} <= {sentence.flags.get(flag) for sentence in SENTENCES}


def test_the_profile_is_saved_with_the_transcript(world):
    world.call(1, KEEP_TALKING | BUSY | {"language": "hinglish"}, "2")
    [saved] = world.mongo["transcripts"].values()
    assert saved["profile"] == {"hindi": True, "busy": True, "confused": False, "frustrated": False}
    assert describe(saved["profile"]) == "Hindi, busy"


def test_a_crash_at_any_save_loses_nothing_of_the_profile(world):
    """Cut the call off at every single save, continue it, and compare with an undisturbed call."""
    replies = [LOST | ANGRY, "1", {}, {"problem": "leaking", "confused": "no"}, {"landmark": "temple"}]
    texts = [reply if isinstance(reply, str) else f"reply {n}" for n, reply in enumerate(replies)]
    line = Line()
    line.extractions = {text: reply for text, reply in zip(texts, replies) if isinstance(reply, dict)}

    def play(left):
        saver = CrashingSaver()
        saver.left = left
        graph = call_graph.CallGraph(world.pg, world.mongo, line.extract, world.answer).compile(saver)

        def customer(_):
            return texts[graph.get_state({"configurable": {"thread_id": "c"}}).values["turn"]]

        with world.pg.transaction(force_rollback=True):
            crashed = False
            try:
                state = run_call(graph, 1, customer, call_id="c")
            except Crash:
                crashed, saver.left = True, None
                state = run_call(graph, 1, customer, call_id="c")
        keep = ("outcome", "profile", "extra_used", "asked", "say", "problem", "landmark", "transcript")
        return crashed, {key: state[key] for key in keep}

    _, expected = play(None)
    assert expected["outcome"] == "confirmed" and expected["extra_used"]
    for left in itertools.count():
        crashed, result = play(left)
        assert result == expected, f"after a crash at save {left}"
        if not crashed:
            break
    assert left > 20


# --- The detection test must be able to fail ---


def right(asked, said):
    sentence = next(s for s in SENTENCES if (s.asked, s.said) == (asked, said))
    values = {name: wanted[0] if isinstance(wanted, tuple) else wanted for name, wanted in sentence.fields.items()}
    return CustomerReply(**EMPTY | {name: "said" if value is ... else value for name, value in values.items()} | sentence.flags)


def test_the_detection_test_can_pass_and_fail(tmp_path, monkeypatch):
    monkeypatch.setattr(profiles, "RESULTS", tmp_path / "results.md")
    monkeypatch.setattr(profiles, "ROOT", tmp_path)
    assert profiles.run(right, pause=0) == 0
    assert profiles.run(lambda *_: CustomerReply(**EMPTY), pause=0) == 1
    copied = lambda asked, said: right(asked, said).model_copy(update={"landmark": "a temple"} if said == "Okay" else {})
    assert profiles.run(copied, pause=0) == 1  # One detail copied from an example is enough.
