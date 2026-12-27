"""Graph 1: one phone call with one customer.

    check_do_not_call -> calling_agent <-> listen -> understand -> (one of the below)
                      -> intake_agent  <-> listen, in a new customer's first call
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
from datetime import date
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
from voice_agent.schemas import FLAGS, CustomerReply, NewCustomerReply

log = logging.getLogger(__name__)

KEYS = {"1": "confirm", "2": "cancel", "3": "reschedule"}
# A customer may say the number instead of pressing it, and speech recognition writes it as a word.
SPOKEN_KEYS = {
    "one": "1", "ek": "1", "एक": "1", "two": "2", "do": "2", "दो": "2", "three": "3", "teen": "3", "तीन": "3",
}
AFTERNOON = {"2-4", "4-6"}
DETAILS = ("problem", "landmark")
MAX_ASKS = 2  # For each detail.
# In a new customer's first call, asked for in this order. Only the problem may stay unknown.
NEW_DETAILS = (("customer", "appliance"), ("problem", "address"))
APPLIANCES = {  # Other names for what the technicians repair.
    "fridge": "refrigerator", "ac": "air conditioner", "a/c": "air conditioner", "water heater": "geyser",
    "microwave oven": "microwave", "washer": "washing machine",
}
MAX_TURNS = 12
KEY_STAGES = {"menu", "read_back"}  # Where the agent asks for a key press.
# Hindi speakers also say "OK" or "yes, confirm", so a short English reply does not change the language.
MIN_ENGLISH_WORDS = 4

# How every call starts.
NEW_CALL = {
    "turn": 0, "menu_misses": 0, "time_misses": 0, "say": "", "profile": dict.fromkeys(FLAGS, False),
    "extra_used": False, "acknowledgement": [], "answer": "",
}

# Outcomes where nobody agreed to a visit, so it must wait for a person.
NEEDS_PERSON = {"urgent", "do_not_call", "needs_human", "failed"}


class CallFailed(Exception):
    """Both models failed. Raised after saving, so the LangSmith trace shows a failed run."""

    def __init__(self, reason: str, say: str = ""):
        super().__init__(reason)
        self.say = say  # The agent's last words.


class CallState(TypedDict, total=False):
    call_id: str
    visit_id: int | None  # None in a new customer's first call, until they are booked.
    attempt: int
    # A new customer's first call
    enquiry_id: int
    day: str  # The day offered, kept in case the call is continued after midnight.
    address: str | None
    time_asked: bool
    offered: list[str]  # The times in the last question, so that "yes" to a single one takes it.
    waiting: bool  # They get a place on the waiting list instead of a time.
    read_out: list[str] | None  # What was last read back. They agree to exactly this.
    customer_id: int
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
    stage: str  # menu or details; intake or read_back for a new customer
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


def extract_new_customer(question: str, reply: str) -> NewCustomerReply:
    return ask("call", NewCustomerReply, reply_messages(question, reply, new_customer=True))


class CallGraph:
    """The steps of a call, with the databases and model they use passed in for testing."""

    def __init__(self, pg, mongo_db, extract: Callable[[str, str], CustomerReply] = extract_reply,
                 answer: Callable[[str, str], rag.Answer] | None = None,
                 extract_new: Callable[[str, str], NewCustomerReply] = extract_new_customer):
        self.pg, self.mongo, self.extract, self.extract_new = pg, mongo_db, extract, extract_new
        self.answer = answer or (lambda question, language: rag.answer(pg, question, language))

    # --- Steps ---

    def check_do_not_call(self, state: CallState) -> dict:
        if state.get("enquiry_id"):
            return self.open_enquiry(state)
        booking = postgres.load_booking(self.pg, state["visit_id"])
        if booking is None:
            raise ValueError(f"Visit {state['visit_id']} has no booking to call about.")
        update = {
            "customer": booking["name"], "appliance": booking["appliance"], "slot": booking["slot"],
            "language": booking["language"], "problem": booking["problem"],
            "landmark": booking["landmark"],
            "stage": "menu", "asked": dict.fromkeys(DETAILS, 0),
        } | NEW_CALL
        if booking["do_not_call"]:
            update |= end("do_not_call", "Not called: the customer asked us not to call.")
        return update

    def open_enquiry(self, state: CallState) -> dict:
        """The start of a new customer's first call. We know nothing about them yet."""
        enquiry = postgres.load_enquiry(self.pg, state["enquiry_id"])
        if enquiry is None or enquiry["status"] in ("booked", "waiting"):
            raise ValueError(f"Enquiry {state['enquiry_id']} is not open.")
        update = NEW_CALL | {
            "visit_id": None, "language": "english", "stage": "intake", "day": postgres.tomorrow().isoformat(),
            "asked": dict.fromkeys(sum(NEW_DETAILS, ()), 0), "customer": None, "appliance": None, "address": None,
            "problem": None, "landmark": None, "slot": None, "time_settled": False, "time_asked": False,
            "offered": [], "waiting": False, "read_out": None,
        }
        if enquiry["status"] == "closed":
            update |= end("do_not_call", "Not called: this enquiry was closed.")
        return update

    def intake_agent(self, state: CallState) -> dict:
        """Get to know a new customer: who and what, then where, then when. Saves only what they agreed to."""
        say, heard = lines_for(state), heard_reply(state)
        if state["turn"] == 0:
            first = list(NEW_DETAILS[0])
            return {"say": join(say.NEW_GREETING, say.ask_new(first, None)),
                    "asked": state["asked"] | dict.fromkeys(first, 1)}
        if state["stage"] == "read_back" and postgres.load_enquiry(self.pg, state["enquiry_id"])["customer_id"]:
            return self.save_new(state)  # Stopped just after saving. Their own booking now fills the slot.
        if heard and heard.intent == "cancel":
            return {"say": last_words(state, say.NOT_NEEDED)} | end("cancelled", "The new customer does not want a visit.")

        update = self.new_time(state, heard)
        time_question = update.pop("time_question")
        now, asked = {**state, **update}, state["asked"]
        counts = not side_question(heard)
        if counts and extra_chance(state, heard):
            counts, update["extra_used"] = False, True
        handed_over = {"say": last_words(state, say.NEW_TO_HUMAN)}

        for group in NEW_DETAILS:
            missing = [field for field in group if not now[field]]
            tired = [field for field in missing if asked[field] >= MAX_ASKS and counts]
            if [field for field in tired if field != "problem"]:
                return update | handed_over | end("needs_human", f"New customer: no {name_of(tired)} after two tries.")
            missing = [field for field in missing if field not in tired]
            if missing:
                if flags(state)["confused"]:
                    missing = missing[:1]
                new = any(asked[field] == 0 for field in missing) and group != NEW_DETAILS[0]
                if counts or new:
                    update["asked"] = asked | {field: min(asked[field] + 1, MAX_ASKS) for field in missing}
                return update | {"stage": "intake", "read_out": None, "say": spoken(
                    state, say.thanks(now["customer"]) if new else "", say.ask_new(missing, now["appliance"]))}

        if not now["time_settled"]:
            misses = state["time_misses"] + (state["time_asked"] and counts)
            if misses >= 2:
                return update | handed_over | end(
                    "needs_human", f"New customer: no clear time after two tries. Last reply: {state['reply']}")
            return update | {"stage": "intake", "read_out": None, "time_asked": True, "time_misses": misses,
                             "say": spoken(state, time_question)}

        details = read_out(now, say)
        agreed = state["kind"] == "key" or bool(heard and heard.intent == "confirm")
        if state["read_out"] == facts(now) and state["stage"] == "read_back":
            if agreed:
                return update | self.save_new(now)
            misses = state["menu_misses"] + counts
            if misses >= 2:
                return update | handed_over | end(
                    "needs_human", f"New customer: the details were not agreed. Last reply: {state['reply']}")
            return update | {"menu_misses": misses,
                             "say": spoken(state, say.NOT_UNDERSTOOD if counts else "", say.read_back(details))}
        return update | {"stage": "read_back", "read_out": facts(now), "say": spoken(state, say.read_back(details))}

    def new_time(self, state: CallState, heard: CustomerReply | None) -> dict:
        """When the new customer wants the visit. `time_question` is what to ask if that is still open."""
        say = lines_for(state)
        slot = heard.preferred_slot if heard else None
        day = heard.preferred_date if heard else None
        if day and day.strip().lower() != "tomorrow":
            return settled(wanted_day=day, wanted_slot=slot)
        undecided = bool(heard) and not slot and (
            heard.intent in ("reschedule", "not_home")
            or heard.slot_is_vague and (heard.part_of_day is not None or not state["time_settled"])
        )
        if state.get("wanted_day") and not day and not undecided:  # "Sunday" earlier, then "2 to 4" means Sunday.
            return settled(wanted_day=state["wanted_day"], wanted_slot=slot or state.get("wanted_slot"))
        wish = slot or (None if undecided else state["slot"])
        if not state["appliance"]:  # Kept until we know who could come.
            return {"slot": wish, "time_question": ""}
        if not postgres.is_repaired(self.pg, state["appliance"]):
            return settled(waiting=True)  # The decision agent passes these to a person.

        free = postgres.slots_for(self.pg, state["appliance"], date.fromisoformat(state["day"]))
        if not wish and len(state["offered"]) == 1 and heard and heard.intent == "confirm" and not state["time_settled"]:
            wish = state["offered"][0]
        if wish in free:
            return settled(slot=wish)
        if not free and not undecided:
            # They were told that tomorrow is full, and named no other day.
            told = state["time_asked"] and not state["offered"] and heard and not side_question(heard) and heard.confused != "yes"
            if state["waiting"] or told:
                return settled(waiting=True)
        after = [s for s in free if heard and heard.part_of_day and (s in AFTERNOON) == (heard.part_of_day == "after_lunch")]
        offered = after or free
        question = say.offer(offered) if offered else say.nothing_free(state["appliance"])
        if heard and heard.intent == "not_home":
            question = say.WHICH_DAY
        elif wish and free:
            question = join(say.slot_full(wish), question)
        return settled() | {"time_settled": False, "offered": offered, "time_question": question}

    def save_new(self, state: dict) -> dict:
        """They agreed to what was read out, so make the profile."""
        say = lines_for(state)
        slot, day = state["slot"], state.get("wanted_day")
        saved = postgres.save_new_customer(
            self.pg, state["enquiry_id"], date.fromisoformat(state["day"]), name=state["customer"],
            language=state["language"], slot=slot, wanted_day=day,
            **{key: state.get(key) for key in ("address", "appliance", "problem", "landmark", "wanted_slot")},
        )
        if saved is None:
            free = postgres.slots_for(self.pg, state["appliance"], date.fromisoformat(state["day"]))
            question = say.offer(free) if free else say.nothing_free(state["appliance"])
            return settled() | {"time_settled": False, "offered": free, "time_question": "", "time_asked": True,
                                "stage": "intake", "read_out": None, "say": spoken(state, say.JUST_TAKEN, question)}
        ids = {"customer_id": saved["customer_id"], "visit_id": saved["visit_id"]}
        if slot:
            return ids | {"say": last_words(state, say.booked(slot))} | end("booked", f"New customer, booked for {slot}.")
        if day:
            time = f", {English.SPOKEN[state['wanted_slot']]}" if state.get("wanted_slot") else ""
            return ids | {"say": last_words(state, say.office_will_call(say.when(state.get("wanted_slot"), day)))} | end(
                "another_day", f"New customer, asked for another day: {day}{time}.")
        return ids | {"say": last_words(state, say.office_will_call(None))} | end(
            "waiting_list", f"New customer, on the waiting list for a {state['appliance']} repair.")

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
        if said and state["stage"] in KEY_STAGES:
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
        enquiry = state.get("enquiry_id")
        postgres.save_response(self.pg, state["call_id"], turn, state["visit_id"], kind, reply, enquiry)
        update: dict = {"kind": kind, "heard": None, "danger": False, "acknowledgement": [], "answer": ""}

        if kind == "no_answer":
            return update | {"say": ""} | self.hung_up(state)
        if kind == "speech":
            update["danger"] = mentions_danger(reply)
            update["language"] = next_language(state, reply)
            try:
                heard = (self.extract_new if enquiry else self.extract)(state["say"], reply)
            except ModelsFailed as error:
                if update["danger"]:  # The keyword check still works without a model.
                    return update | {"problem": reply}
                return update | {"say": lines_for(state | update).FAILED} | end("failed", f"Both models failed. {error}")
            mongo.save_extraction(self.mongo, state["call_id"], turn, state["visit_id"], reply, heard.model_dump(), enquiry)
            update |= {
                "heard": heard.model_dump(),
                "language": next_language(state, reply, heard),
                "profile": next_profile(flags(state), heard),
                "danger": update["danger"] or heard.is_urgent,
                "do_not_call": heard.do_not_call,
                "problem": heard.problem or state.get("problem"),
                "landmark": heard.landmark or state.get("landmark"),
            }
            if enquiry:
                update |= {
                    "customer": heard.name or state["customer"], "address": heard.address or state["address"],
                    "appliance": appliance_name(heard.appliance) or state["appliance"],
                    "problem": state["problem"] if says_nothing(heard.problem) else heard.problem,
                    "landmark": without_near(heard.landmark) or state["landmark"],
                }
            update["acknowledgement"] = newly_noticed(flags(state), update["profile"])
        if turn >= MAX_TURNS:
            now = state | update
            say = lines_for(now)
            update |= {"say": last_words(now, say.NEW_TO_HUMAN if enquiry else say.TO_HUMAN)} | end("needs_human", f"No result after {MAX_TURNS} turns.")
        return update

    def hung_up(self, state: CallState) -> dict:
        if state["turn"] == 1:
            tries = "twice" if state["attempt"] > 1 else "once"
            return end("no_answer", f"No answer, tried {tries}.")
        if state.get("enquiry_id"):  # Nothing is saved that they did not agree to.
            return end("needs_human", "The new customer hung up before agreeing to the details.")
        if state.get("time_settled"):
            missing = [field for field in DETAILS if not state.get(field)]
            return self.agreed(state, missing) | {"say": ""}
        return end("needs_human", "The call ended before anything was agreed.")

    def safety(self, state: CallState) -> dict:
        """Advise the customer and alert a person now, not after the other calls."""
        reason = f"Possible danger: {state['reply']}"
        self.log_outcome(state, "urgent", reason)
        about = f"enquiry {state['enquiry_id']}" if state.get("enquiry_id") else f"visit {state['visit_id']}"
        log.warning("URGENT, %s, %s: %s", about, state["customer"], reason)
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
            sent_to_human=decision == "question_passed_on", enquiry_id=state.get("enquiry_id"),
            blocking=False,  # The visit can go ahead without the answer.
        )
        return {"answer": answer}

    def save_call(self, state: CallState) -> dict:
        outcome, reason = state["outcome"], state["reason"]
        will_retry = outcome == "no_answer" and state["attempt"] == 1
        if state.get("enquiry_id"):  # Whatever they agreed to is saved already.
            if outcome in ("do_not_call", "cancelled"):
                postgres.close_enquiry(self.pg, state["enquiry_id"])
        elif not will_retry:
            postgres.finish_visit(
                self.pg, state["visit_id"], outcome, reason,
                **{key: state.get(key) for key in ("problem", "landmark", "wanted_slot", "wanted_day")},
                do_not_call=bool(state.get("do_not_call")),
            )
        self.log_outcome(state, outcome, reason)
        last_words = [{"agent": state["say"], "customer": None}] if state["say"] else []
        turns = state.get("transcript", []) + last_words
        mongo.save_transcript(self.mongo, state["call_id"], state["visit_id"], outcome, turns, call_profile(state),
                              state.get("enquiry_id"))
        return {}

    def fail_run(self, state: CallState) -> dict:
        raise CallFailed(state["reason"], state["say"])

    def log_outcome(self, state: CallState, outcome: str, reason: str) -> None:
        blocking = outcome in NEEDS_PERSON or (outcome == "no_answer" and state["attempt"] > 1)
        mongo.log_decision(
            self.mongo, state["call_id"], "outcome", visit_id=state["visit_id"], decision=outcome, reason=reason,
            sent_to_human=blocking or outcome == "another_day",  # The office books the new day.
            blocking=blocking, enquiry_id=state.get("enquiry_id"),
        )

    # --- Wiring ---

    def compile(self, checkpointer):
        graph = StateGraph(CallState)
        for step in (
            self.check_do_not_call, self.intake_agent, self.calling_agent, self.detail_agent, self.listen, self.understand,
            self.safety, self.stop_calling, self.faq_lookup, self.save_call, self.fail_run,
        ):
            graph.add_node(step.__name__, step)
        graph.add_edge(START, "check_do_not_call")
        graph.add_conditional_edges("check_do_not_call", route_start, ["calling_agent", "intake_agent", "save_call"])
        graph.add_conditional_edges("intake_agent", route_details, ["listen", "save_call"])
        graph.add_conditional_edges("calling_agent", route_choice, ["listen", "detail_agent", "save_call"])
        graph.add_conditional_edges("detail_agent", route_details, ["listen", "save_call"])
        graph.add_edge("listen", "understand")
        graph.add_conditional_edges(
            "understand", route_reply,
            ["safety", "stop_calling", "save_call", "faq_lookup", "intake_agent", "calling_agent", "detail_agent"],
        )
        graph.add_conditional_edges("faq_lookup", route_agent, ["intake_agent", "calling_agent", "detail_agent"])
        graph.add_edge("safety", "save_call")
        graph.add_edge("stop_calling", "save_call")
        graph.add_conditional_edges("save_call", route_end, ["fail_run", END])
        return graph.compile(checkpointer=checkpointer)


# --- Routing: plain Python, in order of importance ---


def route_start(state: CallState) -> str:
    if state.get("outcome"):
        return "save_call"
    return "intake_agent" if state.get("enquiry_id") else "calling_agent"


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
    if state.get("enquiry_id"):
        return "intake_agent"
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


def settled(**time) -> dict:
    """The one way to set the time in a first call, so that nothing of an earlier choice is left over."""
    return {"time_settled": True, "slot": None, "wanted_day": None, "wanted_slot": None, "waiting": False,
            "time_question": ""} | time


def facts(state: dict) -> list:
    """What a new customer agrees to, in the form that is saved. Capital letters are no change."""
    fields = ("customer", "appliance", "problem", "address", "landmark", "slot", "wanted_day", "wanted_slot", "waiting")
    return [value.casefold() if isinstance(value := state.get(field), str) else value for field in fields]


def read_out(state: dict, say: type[English] | type[Hindi]) -> list[str]:
    """The same facts, as the agent says them."""
    when = say.ON_WAITING_LIST if state["waiting"] else say.when(state["slot"] or state.get("wanted_slot"), state.get("wanted_day"))
    near = say.near(state["landmark"]) if state["landmark"] else None
    return [part for part in (state["customer"], state["appliance"], state["problem"], state["address"], near, when) if part]


def name_of(fields: list[str]) -> str:
    return " or ".join("name" if field == "customer" else field for field in fields)


def says_nothing(problem: str | None) -> bool:
    """A new customer always says that it is "not working". The technician needs to know what is wrong."""
    vague = r"(it |it's |it is |is |the |machine )*(not|isn't|isnt|stopped|has stopped) working( properly)?|broken|faulty|(needs )?repair"
    return not problem or bool(re.fullmatch(vague, problem.strip().lower().rstrip(".")))


def without_near(landmark: str | None) -> str | None:
    """The agent adds "near" itself, and the model may repeat it from the agent's line."""
    return re.sub(r"^near (the )?", "", landmark.strip(), flags=re.IGNORECASE) if landmark else None


def appliance_name(heard: str | None) -> str | None:
    name = (heard or "").strip().lower()
    return APPLIANCES.get(name, name) or None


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
    if not state.get("heard"):
        return None
    kind = NewCustomerReply if state.get("enquiry_id") else CustomerReply
    return kind(**dict.fromkeys(FLAGS, "not_said") | state["heard"])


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
    """Digits are key presses only when the agent asks for a key. Otherwise, "2" is more likely to mean a time."""
    reply = state["reply"]
    if reply is None:
        return "no_answer"
    if state["stage"] in KEY_STAGES and re.fullmatch(r"[\d*#]+", reply):
        allowed = {"1"} if state["stage"] == "read_back" else {"2", "3"} if state.get("not_home") else set(KEYS)
        return "key" if reply in allowed else "wrong_key"
    return "speech"


# --- Running a call ---


def new_call(visit_id: int | None, attempt: int, enquiry_id: int | None = None) -> dict:
    """What a call starts from: a visit, or an enquiry for a new customer's first call."""
    about, who = (("enquiry", {"enquiry_id": enquiry_id}) if enquiry_id else ("visit", {"visit_id": visit_id}))
    call_id = f"{about}{enquiry_id or visit_id}-try{attempt}-{uuid.uuid4().hex[:8]}"
    return {"call_id": call_id, "attempt": attempt} | who


def run_call(graph, visit_id: int | None, get_reply: Callable[[str], str | None], *, attempt: int = 1,
             call_id: str | None = None, enquiry_id: int | None = None) -> dict:
    """Run one call to its end. `get_reply` says a line and returns the reply, or None for silence.

    Pass the call_id of an unfinished call to continue it. A finished one is left alone.
    """
    fresh = new_call(visit_id, attempt, enquiry_id)
    call_id = fresh["call_id"] = call_id or fresh["call_id"]
    config = {"configurable": {"thread_id": call_id}}
    # None means "continue from what is saved", which does nothing if the call is finished. Do not
    # use `next` to see if it is: that is also empty just after a crash between two steps.
    start = None if graph.get_state(config).values else fresh

    # Each pause would otherwise be a trace of its own. This keeps the call in one.
    with langsmith.trace("call", inputs={k: v for k, v in fresh.items() if k != "call_id"},
                         metadata={"thread_id": call_id}) as trace:
        state = graph.invoke(start, config)
        while "__interrupt__" in state:
            reply = get_reply(state["__interrupt__"][0].value)
            state = graph.invoke(Command(resume={"text": reply}), config)
        trace.end(outputs={"outcome": state["outcome"], "reason": state["reason"]})
    return state


def start_call(graph, visit_id: int | None, attempt: int = 1, enquiry_id: int | None = None) -> dict:
    """Start a call that is answered one turn at a time, as from the browser. See answer_call."""
    fresh = new_call(visit_id, attempt, enquiry_id)
    return _step(graph, fresh, fresh["call_id"])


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


def call_customer(graph, visit_id: int | None, get_reply: Callable[[str], str | None],
                  enquiry_id: int | None = None) -> dict:
    """Call, and call once more if nobody answers."""
    state = run_call(graph, visit_id, get_reply, enquiry_id=enquiry_id)
    if state["outcome"] == "no_answer":
        state = run_call(graph, visit_id, get_reply, attempt=2, enquiry_id=enquiry_id)
    return state
