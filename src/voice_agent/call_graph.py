"""Graph 1: one phone call with one customer.

    check_do_not_call -> calling_agent <-> listen -> understand -> (one of the below)
      safety, stop_calling                -> save_call
      faq_lookup -> calling_agent or detail_agent, then listen again or save_call

The model turns a reply into JSON (in `understand`) and answers questions from the FAQ
(in `faq_lookup`). Which step comes next is
decided by the plain Python functions named route_*.
"""

import logging
import operator
import re
import uuid
from collections.abc import Callable
from typing import Annotated, TypedDict

import langsmith
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from voice_agent import rag
from voice_agent.danger import mentions_danger
from voice_agent.db import mongo, postgres
from voice_agent.messages import English, Hindi, lines, without_examples
from voice_agent.models import ModelsFailed, ask
from voice_agent.prompts import reply_messages
from voice_agent.schemas import FLAGS, CustomerReply

log = logging.getLogger(__name__)

KEYS = {"1": "confirm", "2": "cancel", "3": "reschedule"}
# A customer may say the number instead of pressing it, and speech recognition writes it as a word.
SPOKEN_KEYS = {
    "one": "1", "ek": "1", "एक": "1", "two": "2", "do": "2", "दो": "2", "three": "3", "teen": "3", "तीन": "3",
}
AFTERNOON = {"2-4", "4-6"}
DETAILS = ("problem", "landmark")
MAX_ASKS = 2  # For each detail.
MAX_TURNS = 12
# Hindi speakers also say "OK" or "yes, confirm", so a short English reply does not change the language.
MIN_ENGLISH_WORDS = 4

# Outcomes where nobody agreed to a visit, so it must wait for a person.
NEEDS_PERSON = {"urgent", "do_not_call", "needs_human", "failed"}


class CallFailed(Exception):
    """Both models failed. Raised after saving, so the LangSmith trace shows a failed run."""

    def __init__(self, reason: str, say: str = ""):
        super().__init__(reason)
        self.say = say  # The agent's last words.


class CallState(TypedDict, total=False):
    call_id: str
    visit_id: int
    attempt: int
    # The booking
    customer: str
    appliance: str
    slot: str  # The slot they hold now.
    language: str  # hindi or english: what the agent speaks now. Starts as the one on record.
    # How the customer is on this call. It changes how the agent asks, never what happens to the visit.
    profile: dict[str, bool]  # One entry for each of FLAGS.
    extra_used: bool  # The one extra chance for a confused customer.
    # This turn
    turn: int
    say: str
    reply: str | None
    kind: str  # key, wrong_key, no_answer or speech
    heard: dict | None  # A CustomerReply, when they spoke.
    danger: bool
    acknowledgement: list[str]  # Flags that came on with this reply. Written only by `understand`.
    answer: str  # Reply to a side question. Written only by `faq_lookup`.
    # Progress
    stage: str  # menu or details
    decision: str | None  # confirm or reschedule
    not_home: bool  # They withdrew: the old slot can no longer be kept by a plain "yes".
    time_settled: bool
    menu_misses: int
    time_misses: int
    asked: dict[str, int]  # How often each of problem and landmark was asked for.
    detail_asks: int  # Only in calls saved before `asked` existed.
    # What they told us
    problem: str | None
    landmark: str | None
    wanted_slot: str | None
    wanted_day: str | None
    do_not_call: bool
    # The end
    outcome: str | None
    reason: str
    transcript: Annotated[list[dict], operator.add]


def extract_reply(question: str, reply: str) -> CustomerReply:
    return ask("call", CustomerReply, reply_messages(without_examples(question), reply))


class CallGraph:
    """The steps of a call, with the databases and model they use passed in for testing."""

    def __init__(self, pg, mongo_db, extract: Callable[[str, str], CustomerReply] = extract_reply,
                 answer: Callable[[str, str], rag.Answer] | None = None):
        self.pg, self.mongo, self.extract = pg, mongo_db, extract
        self.answer = answer or (lambda question, language: rag.answer(pg, question, language))

    # --- Steps ---

    def check_do_not_call(self, state: CallState) -> dict:
        booking = postgres.load_booking(self.pg, state["visit_id"])
        if booking is None:
            raise ValueError(f"Visit {state['visit_id']} has no booking to call about.")
        update = {
            "customer": booking["name"], "appliance": booking["appliance"], "slot": booking["slot"],
            "language": booking["language"], "problem": booking["problem"],
            "landmark": booking["landmark"],
            "stage": "menu", "turn": 0, "menu_misses": 0, "time_misses": 0, "say": "",
            "asked": dict.fromkeys(DETAILS, 0), "profile": dict.fromkeys(FLAGS, False), "extra_used": False,
            "acknowledgement": [], "answer": "",
        }
        if booking["do_not_call"]:
            update |= end("do_not_call", "Not called: the customer asked us not to call.")
        return update

    def calling_agent(self, state: CallState) -> dict:
        """The menu, and every change of mind: confirm, cancel, reschedule or not home."""
        say = lines_for(state)
        if state["turn"] == 0:
            return {"say": say.greeting(state["customer"], state["appliance"], state["slot"])}

        heard = heard_reply(state)
        choice = KEYS.get(state["reply"]) if state["kind"] == "key" else heard.intent if heard else None
        if choice == "question" and not side_question(heard):
            choice = "other"
        gave_time = bool(heard and (heard.preferred_slot or heard.preferred_date or heard.slot_is_vague))
        if choice in ("other", "question", "not_home") and gave_time:
            choice = "reschedule"  # "I'm out, come on Sunday"
        not_home = state.get("not_home", False) or bool(heard and heard.intent == "not_home")

        if choice == "cancel":
            return {"say": last_words(state, say.CANCELLED)} | end("cancelled", "The customer cancelled.")
        if choice == "reschedule" or (choice == "confirm" and not not_home):
            return {"decision": choice, "not_home": not_home, "time_settled": choice == "confirm"}

        # Still at the menu. After "I won't be home", a plain "yes" does not confirm.
        menu = say.NOT_HOME_MENU if not_home else say.MENU
        update = {"stage": "menu", "decision": None, "time_settled": False, "not_home": not_home}
        if (not_home and not state.get("not_home")) or choice == "question":
            return update | {"say": spoken(state, menu)}
        if extra_chance(state, heard):
            return update | {"extra_used": True, "say": spoken(state, menu)}
        misses = state["menu_misses"] + 1
        if misses >= 2:
            return update | {"say": last_words(state, say.TO_HUMAN)} | end(
                "needs_human", f"No clear choice after two tries. Last reply: {state['reply']}"
            )
        sorry = say.NOT_UNDERSTOOD
        if flags(state)["frustrated"]:  # The first time, the acknowledgement has just apologised.
            sorry = "" if "frustrated" in state.get("acknowledgement", []) else say.STILL_NOT_UNDERSTOOD
        return update | {"menu_misses": misses, "say": spoken(state, sorry, menu)}

    def detail_agent(self, state: CallState) -> dict:
        """Settle the time, then collect the problem and landmark, asking for each at most twice.

        A confused customer is asked one thing at a time: the time, then the problem, then the landmark.
        """
        say, heard = lines_for(state), heard_reply(state)
        update = {"stage": "details"} | self.settle_time(state, heard)
        time_question = update.pop("time_question", "")
        now = {**state, **update}
        if now["time_misses"] >= 2:
            return update | {"say": last_words(state, say.TO_HUMAN)} | end(
                "needs_human", f"No clear time after two tries. Last reply: {state['reply']}"
            )

        missing = [field for field in DETAILS if not now.get(field)]
        asked = state.get("asked") or dict.fromkeys(DETAILS, state.get("detail_asks", 0))
        if now["time_settled"]:
            questions_left = [field for field in missing if asked[field] < MAX_ASKS]
            if not questions_left:
                return update | self.agreed(now, missing)
            missing = questions_left
        if flags(state)["confused"]:
            missing = missing[:1] if now["time_settled"] else []

        first = state["stage"] == "menu"
        opening = say.confirm_time(now["slot"]) if first and now["decision"] == "confirm" else ""
        questions = join(time_question, opening)
        if missing:
            questions = join(questions, say.ask_details(missing))
            if asked[missing[0]] and extra_chance(now, heard) and not side_question(heard):  # They did not follow this very question.
                update["extra_used"] = True
            elif not side_question(heard):
                update["asked"] = asked | {field: asked[field] + 1 for field in missing}
        return update | {"say": spoken(state, questions)}

    def settle_time(self, state: CallState, heard: CustomerReply | None) -> dict:
        """Work out when they want the visit. Adds `time_question` if that is still open."""
        say = lines_for(state)
        settled = state["time_settled"]
        keep = None if state.get("not_home") else state["slot"]
        slot = heard.preferred_slot if heard else None
        day = heard.preferred_date if heard else None

        def ask_again(prefix: str = "", part: str | None = None, miss: bool = True, **more) -> dict:
            # Undecided is not confused: after an unclear time, a second one still goes to a person.
            if miss and not (slot or heard and heard.slot_is_vague or state["time_misses"]) and extra_chance(state, heard):
                miss, more = False, more | {"extra_used": True}
            free = postgres.open_slots(self.pg, state["visit_id"])
            if part:
                free = [s for s in free if (s in AFTERNOON) == (part == "after_lunch")]
            return more | {
                "decision": "reschedule", "time_settled": False, "wanted_day": None,
                "time_misses": state["time_misses"] + miss,
                "time_question": join(prefix, say.ask_time(free, keep, part)),
            }

        if day and day.strip().lower() != "tomorrow":
            return {"wanted_day": day, "wanted_slot": slot, "time_settled": True}
        if state.get("wanted_day") and day is None:  # "Sunday" earlier, then "2 to 4" means Sunday.
            return {"wanted_slot": slot or state.get("wanted_slot")}
        if slot:
            if slot == state["slot"] or postgres.hold_slot(self.pg, state["visit_id"], slot):
                return {"slot": slot, "time_settled": True, "wanted_day": None, "not_home": False}
            return ask_again(say.slot_full(slot), wanted_slot=slot)
        # An agreed time is only reopened by a hint of a different one. Models sometimes
        # mark a reply as vague when it does not mention time at all.
        if heard and heard.slot_is_vague and (heard.part_of_day or not settled):
            return ask_again(part=heard.part_of_day)
        if settled and not (heard and heard.intent == "reschedule"):
            return {}
        if heard and heard.intent == "confirm" and keep:
            return {"time_settled": True}  # "Fine, keep the old time."
        just_arrived = state["stage"] == "menu"
        return ask_again(miss=not (just_arrived or side_question(heard)))

    def agreed(self, state: dict, missing: list[str]) -> dict:
        """The call ends with a time that the customer accepted."""
        say = lines_for(state)
        note = f" Not given: {', '.join(missing)}." if missing else ""
        if state.get("wanted_day"):
            slot = state.get("wanted_slot")
            time = f", {English.SPOKEN[slot]}" if slot else ""  # Reasons are for the office, in English.
            return {"say": last_words(state, say.another_day(state["wanted_day"], slot))} | end(
                "another_day", f"The customer asked for another day: {state['wanted_day']}{time}.{note}"
            )
        return {"say": last_words(state, say.confirmed(state["slot"]))} | end(
            "confirmed", f"The customer agreed to {state['slot']}.{note}"
        )

    def listen(self, state: CallState) -> dict:
        """Pause until the customer replies.

        This step does nothing else, because it starts again from the top when resumed.
        """
        reply = interrupt(state["say"])["text"]
        said = reply.strip() if reply and reply.strip() else None
        if said and state["stage"] == "menu":
            said = spoken_key(said) or said
        return {
            "reply": said,
            "turn": state["turn"] + 1,
            "transcript": [{"agent": state["say"], "customer": reply}],
        }

    def understand(self, state: CallState) -> dict:
        """Save the reply, then turn speech into JSON and note anything that matters."""
        reply, turn = state["reply"], state["turn"]
        kind = reply_kind(state)
        postgres.save_response(self.pg, state["call_id"], turn, state["visit_id"], kind, reply)
        update: dict = {"kind": kind, "heard": None, "danger": False, "acknowledgement": [], "answer": ""}

        if kind == "no_answer":
            return update | {"say": ""} | self.hung_up(state)
        if kind == "speech":
            update["danger"] = mentions_danger(reply)
            update["language"] = next_language(state, reply)
            try:
                heard = self.extract(state["say"], reply)
            except ModelsFailed as error:
                if update["danger"]:  # The keyword check still works without a model.
                    return update | {"problem": reply}
                return update | {"say": lines_for(state | update).FAILED} | end("failed", f"Both models failed. {error}")
            mongo.save_extraction(self.mongo, state["call_id"], turn, state["visit_id"], reply, heard.model_dump())
            update |= {
                "heard": heard.model_dump(),
                "language": next_language(state, reply, heard),
                "profile": next_profile(flags(state), heard),
                "danger": update["danger"] or heard.is_urgent,
                "do_not_call": heard.do_not_call,
                "problem": heard.problem or state.get("problem"),
                "landmark": heard.landmark or state.get("landmark"),
            }
            update["acknowledgement"] = newly_noticed(flags(state), update["profile"])
        if turn >= MAX_TURNS:
            now = state | update
            update |= {"say": last_words(now, lines_for(now).TO_HUMAN)} | end("needs_human", f"No result after {MAX_TURNS} turns.")
        return update

    def hung_up(self, state: CallState) -> dict:
        if state["turn"] == 1:
            tries = "twice" if state["attempt"] > 1 else "once"
            return end("no_answer", f"No answer, tried {tries}.")
        if state.get("time_settled"):
            missing = [field for field in DETAILS if not state.get(field)]
            return self.agreed(state, missing) | {"say": ""}
        return end("needs_human", "The call ended before anything was agreed.")

    def safety(self, state: CallState) -> dict:
        """Advise the customer and alert a person now, not after the other calls."""
        reason = f"Possible danger: {state['reply']}"
        self.log_outcome(state["call_id"], state["visit_id"], "urgent", reason, state["attempt"])
        log.warning("URGENT, visit %s, %s: %s", state["visit_id"], state["customer"], reason)
        return {"say": lines_for(state).DANGER} | end("urgent", reason)

    def stop_calling(self, state: CallState) -> dict:
        return {"say": lines_for(state).DO_NOT_CALL} | end("do_not_call", "The customer asked us not to call again.")

    def faq_lookup(self, state: CallState) -> dict:
        """Answer from the FAQ and price list. Whatever they do not cover goes to a person."""
        say, heard = lines_for(state), heard_reply(state)
        question, failed = heard.question, False
        try:
            found = self.answer(question, state.get("language", "english"))
            why = "Not covered by the FAQ or price list" if not found.text else "Only partly covered"
        except Exception as error:  # A broken search must not end the call.
            log.warning("FAQ lookup failed: %s", error)
            failed = True
            found, why = rag.Answer(None, complete=False), f"FAQ lookup failed ({type(error).__name__})"
        if found.text and found.complete:
            decision, reason, answer = "question_answered", f"Answered from: {', '.join(found.entries)}", found.text
        else:
            decision, reason = "question_passed_on", f"{why}: {question}"
            passed_on = join(found.text, say.REST_NOT_KNOWN) if found.text else say.NO_ANSWER_KNOWN
            # "Can you make this fast?" is a mood, not a question. The office still gets it, in case it was one.
            only_a_mood = not found.text and not failed and any(getattr(heard, flag) == "yes" for flag in FLAGS)
            answer = "" if only_a_mood else passed_on
        mongo.log_decision(
            self.mongo, state["call_id"], f"question-{state['turn']}", visit_id=state["visit_id"],
            decision=decision, reason=reason,
            sent_to_human=decision == "question_passed_on",
            blocking=False,  # The visit can go ahead without the answer.
        )
        return {"answer": answer}

    def save_call(self, state: CallState) -> dict:
        outcome, reason = state["outcome"], state["reason"]
        will_retry = outcome == "no_answer" and state["attempt"] == 1
        if not will_retry:
            postgres.finish_visit(
                self.pg, state["visit_id"], outcome, reason,
                **{key: state.get(key) for key in ("problem", "landmark", "wanted_slot", "wanted_day")},
                do_not_call=bool(state.get("do_not_call")),
            )
        self.log_outcome(state["call_id"], state["visit_id"], outcome, reason, state["attempt"])
        last_words = [{"agent": state["say"], "customer": None}] if state["say"] else []
        turns = state.get("transcript", []) + last_words
        mongo.save_transcript(self.mongo, state["call_id"], state["visit_id"], outcome, turns, call_profile(state))
        return {}

    def fail_run(self, state: CallState) -> dict:
        raise CallFailed(state["reason"], state["say"])

    def log_outcome(self, call_id: str, visit_id: int, outcome: str, reason: str, attempt: int) -> None:
        blocking = outcome in NEEDS_PERSON or (outcome == "no_answer" and attempt > 1)
        mongo.log_decision(
            self.mongo, call_id, "outcome", visit_id=visit_id, decision=outcome, reason=reason,
            sent_to_human=blocking or outcome == "another_day",  # The office books the new day.
            blocking=blocking,
        )

    # --- Wiring ---

    def compile(self, checkpointer):
        graph = StateGraph(CallState)
        for step in (
            self.check_do_not_call, self.calling_agent, self.detail_agent, self.listen, self.understand,
            self.safety, self.stop_calling, self.faq_lookup, self.save_call, self.fail_run,
        ):
            graph.add_node(step.__name__, step)
        graph.add_edge(START, "check_do_not_call")
        graph.add_conditional_edges("check_do_not_call", route_start, ["calling_agent", "save_call"])
        graph.add_conditional_edges("calling_agent", route_choice, ["listen", "detail_agent", "save_call"])
        graph.add_conditional_edges("detail_agent", route_details, ["listen", "save_call"])
        graph.add_edge("listen", "understand")
        graph.add_conditional_edges(
            "understand", route_reply,
            ["safety", "stop_calling", "save_call", "faq_lookup", "calling_agent", "detail_agent"],
        )
        graph.add_conditional_edges("faq_lookup", route_agent, ["calling_agent", "detail_agent"])
        graph.add_edge("safety", "save_call")
        graph.add_edge("stop_calling", "save_call")
        graph.add_conditional_edges("save_call", route_end, ["fail_run", END])
        return graph.compile(checkpointer=checkpointer)


# --- Routing: plain Python, in order of importance ---


def route_start(state: CallState) -> str:
    return "save_call" if state.get("outcome") else "calling_agent"


def route_reply(state: CallState) -> str:
    if state["danger"]:
        return "safety"
    if state.get("do_not_call"):
        return "stop_calling"
    if state.get("outcome"):
        return "save_call"
    if state["heard"] and state["heard"]["question"]:
        return "faq_lookup"
    return route_agent(state)


def route_agent(state: CallState) -> str:
    """Details go to the detail agent; the menu and changes of mind go to the calling agent."""
    if state["stage"] == "menu":
        return "calling_agent"
    intent = state["heard"]["intent"]
    new_reschedule = intent == "reschedule" and state["decision"] == "confirm"
    left_tomorrow = intent == "not_home" and not state.get("wanted_day")
    return "calling_agent" if intent == "cancel" or new_reschedule or left_tomorrow else "detail_agent"


def route_choice(state: CallState) -> str:
    if state.get("outcome"):
        return "save_call"
    return "detail_agent" if state.get("decision") else "listen"


def route_details(state: CallState) -> str:
    return "save_call" if state.get("outcome") else "listen"


def route_end(state: CallState) -> str:
    return "fail_run" if state["outcome"] == "failed" else END


# --- Small helpers ---


def end(outcome: str, reason: str) -> dict:
    return {"outcome": outcome, "reason": reason}


def join(*parts: str) -> str:
    return " ".join(part for part in parts if part)


def spoken(state: CallState, *parts: str) -> str:
    """The agent's next line: what it just noticed, the answer to a side question, then the next question."""
    noticed = lines_for(state).NOTICED
    return join(*(noticed[flag] for flag in state.get("acknowledgement", [])), state["answer"], *parts)


def last_words(state: CallState, line: str) -> str:
    """The end of the call. Only an apology still makes sense here, not "I will be quick"."""
    say, sorry = lines_for(state), ""
    if flags(state)["frustrated"]:
        sorry = say.NOTICED["frustrated"] if "frustrated" in state.get("acknowledgement", []) else say.SORRY_AGAIN
    return join(sorry, state["answer"], line)


def side_question(heard: CustomerReply | None) -> bool:
    """They only asked something. "What do you mean?" is confusion, and is counted as an unclear reply."""
    return heard is not None and heard.intent == "question" and bool(heard.question or heard.confused != "yes")


def extra_chance(state: CallState, heard: CustomerReply | None) -> bool:
    """Whether an unclear reply is left out of the count: once per call, only for confusion."""
    return heard is not None and heard.confused == "yes" and not state.get("extra_used")


def flags(state: CallState) -> dict[str, bool]:
    """All off in calls saved before this existed."""
    return state.get("profile") or dict.fromkeys(FLAGS, False)


def next_profile(profile: dict[str, bool], heard: CustomerReply) -> dict[str, bool]:
    """yes turns a flag on, no turns it off, not_said leaves it. Key presses and silence never get here."""
    said = {"yes": True, "no": False}
    return {flag: said.get(getattr(heard, flag), profile[flag]) for flag in FLAGS}


def newly_noticed(before: dict[str, bool], now: dict[str, bool]) -> list[str]:
    """The flags to acknowledge. Confused wins over busy, so "I will be quick" is not said to both."""
    order = ("frustrated", "confused") if now["confused"] else ("frustrated", "busy")
    return [flag for flag in order if now[flag] and not before[flag]]


def call_profile(state: CallState) -> dict[str, bool]:
    """The whole profile of the call, with the language, for people to see."""
    return {"hindi": state.get("language") == "hindi", **flags(state)}


def heard_reply(state: CallState) -> CustomerReply | None:
    # The defaults are for calls saved before the flags existed.
    return CustomerReply(**dict.fromkeys(FLAGS, "not_said") | state["heard"]) if state.get("heard") else None


def lines_for(state: CallState) -> type[English] | type[Hindi]:
    """The agent's lines in the language of the call, simple if they are confused, short if they are busy."""
    profile = flags(state)
    version = "simple" if profile["confused"] else "short" if profile["busy"] else "normal"
    return lines(state.get("language", "english"), version)


def next_language(state: CallState, reply: str, heard: CustomerReply | None = None) -> str:
    """What the agent speaks after this reply. Key presses and silence never get here.

    Without `heard`, when the models are down, only Hindi script tells us anything. Otherwise the
    script is no guide: speech recognition sometimes writes an English word in Hindi letters.
    """
    if heard is None:
        return "hindi" if re.search(r"[\u0900-\u097F]", reply) else state.get("language", "english")
    if heard.language != "english":
        return "hindi"
    # Someone reporting danger is answered in the language they used, however few words that was.
    danger = heard.is_urgent or mentions_danger(reply)
    if danger or len(reply.split()) >= MIN_ENGLISH_WORDS:
        return "english"
    return state.get("language", "english")


def spoken_key(reply: str) -> str | None:
    """The key for "One." or "दो", but only if they said nothing else."""
    word = reply.strip(" .,!?।").lower()
    return word if word.isascii() and word.isdigit() else SPOKEN_KEYS.get(word)


def reply_kind(state: CallState) -> str:
    """Digits are key presses only at the menu. Later, "2" is more likely to mean a time."""
    reply = state["reply"]
    if reply is None:
        return "no_answer"
    if state["stage"] == "menu" and re.fullmatch(r"[\d*#]+", reply):
        allowed = {"2", "3"} if state.get("not_home") else set(KEYS)
        return "key" if reply in allowed else "wrong_key"
    return "speech"


# --- Running a call ---


def run_call(graph, visit_id: int, get_reply: Callable[[str], str | None], *, attempt: int = 1,
             call_id: str | None = None) -> dict:
    """Run one call to its end. `get_reply` says a line and returns the reply, or None for silence.

    Pass the call_id of an unfinished call to continue it. A finished one is left alone.
    """
    call_id = call_id or f"visit{visit_id}-try{attempt}-{uuid.uuid4().hex[:8]}"
    config = {"configurable": {"thread_id": call_id}}
    # None means "continue from what is saved", which does nothing if the call is finished. Do not
    # use `next` to see if it is: that is also empty just after a crash between two steps.
    start = None if graph.get_state(config).values else {"call_id": call_id, "visit_id": visit_id, "attempt": attempt}

    # Each pause would otherwise be a trace of its own. This keeps the call in one.
    with langsmith.trace("call", inputs={"visit_id": visit_id, "attempt": attempt},
                         metadata={"thread_id": call_id}) as trace:
        state = graph.invoke(start, config)
        while "__interrupt__" in state:
            reply = get_reply(state["__interrupt__"][0].value)
            state = graph.invoke(Command(resume={"text": reply}), config)
        trace.end(outputs={"outcome": state["outcome"], "reason": state["reason"]})
    return state


def start_call(graph, visit_id: int, attempt: int = 1) -> dict:
    """Start a call that is answered one turn at a time, as from the browser. See answer_call."""
    call_id = f"visit{visit_id}-try{attempt}-{uuid.uuid4().hex[:8]}"
    return _step(graph, {"call_id": call_id, "visit_id": visit_id, "attempt": attempt}, call_id)


def answer_call(graph, call_id: str, turn: int, reply: str | None) -> dict | None:
    """Give the customer's reply to the line of this turn. Returns None if there is no such call.

    The browser may send a reply twice, or again after an error. A reply to an earlier turn is
    ignored, so it can never answer the next question by mistake.
    """
    if not graph.get_state({"configurable": {"thread_id": call_id}}).values:
        return None
    state = _step(graph, None, call_id)  # Finishes a turn that was cut off. Otherwise does nothing.
    if state.get("outcome") or state["turn"] != turn:
        return state
    return _step(graph, Command(resume={"text": reply}), call_id)


def _step(graph, start, call_id: str) -> dict:
    config = {"configurable": {"thread_id": call_id}, "metadata": {"thread_id": call_id}}
    try:
        return graph.invoke(start, config)
    except CallFailed:  # Everything is saved, and the customer still hears that a person takes over.
        return graph.get_state(config).values


def call_customer(graph, visit_id: int, get_reply: Callable[[str], str | None]) -> dict:
    """Call, and call once more if nobody answers."""
    state = run_call(graph, visit_id, get_reply)
    if state["outcome"] == "no_answer":
        state = run_call(graph, visit_id, get_reply, attempt=2)
    return state
