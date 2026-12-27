"""Plays the same calls under any profile and notes what happened to the visits.

outcomes.json holds what the code did before the agent adapted to the customer. To record it again,
after a deliberate change of rules: uv run python tests/outcomes.py
"""

import json
from collections import defaultdict
from pathlib import Path

import fakes
from conftest import Collection, seeded_schema
from langgraph.checkpoint.memory import InMemorySaver

from voice_agent.call_graph import CallGraph, call_customer
from voice_agent.cases import CASES
from voice_agent.db import postgres
from voice_agent.schedule_graph import ScheduleGraph, run_schedule
from voice_agent.schemas import CustomerReply, Judgements

BASELINE = Path(__file__).with_name("outcomes.json")
DETAILS = {"problem": "leaking", "landmark": "Shiv temple"}
VAGUE = {"slot_is_vague": True, "part_of_day": "after_lunch"}
FEE = {"intent": "question", "question": "Fee?"}
AWAY = {"intent": "not_home"}

# Name: (visit, visits whose slots are free, replies). A dict is what the model hears; None is silence.
CALLS = {
    "one detail at a time": (1, [], ["1", {"problem": "leaking"}, {"landmark": "temple"}]),
    "landmark first": (1, [], ["1", {"landmark": "temple"}, {"problem": "leaking"}]),
    "never gives a landmark": (1, [], ["1", {"problem": "leaking"}, {}, {}, None]),
    "everything before being asked": (1, [], [{"intent": "confirm", **DETAILS}]),
    "hangs up after confirming": (1, [], ["1", None]),
    "hangs up after rescheduling": (1, [], ["3", None]),
    "moves to an open slot": (3, [1], ["3", {"preferred_slot": "9-11"}, {"problem": "leaking"}, {"landmark": "temple"}]),
    "details while the time is open": (3, [1], ["3", DETAILS, {"preferred_slot": "9-11"}]),
    "full slot, keeps the old time": (1, [], ["3", {"preferred_slot": "4-6"}, {"intent": "confirm"}, DETAILS]),
    "full slot, twice": (1, [], ["3", {"preferred_slot": "4-6"}, {"preferred_slot": "2-4"}]),
    "another day, then a time": (1, [], ["3", {"preferred_date": "Sunday"}, {"preferred_slot": "2-4", **DETAILS}]),
    "out, but names a day": (1, [], ["1", AWAY | {"preferred_date": "Sunday"} | DETAILS]),
    "out, then only says yes": (1, [], ["1", AWAY, {"intent": "confirm"}, "1"]),
    "out, hangs up": (1, [], ["1", AWAY, None]),
    "changes their mind to cancel": (1, [], ["1", {"problem": "leaking"}, {"intent": "cancel"}]),
    "changes their mind about the time": (3, [1], ["1", {"intent": "reschedule"}, {"preferred_slot": "9-11", **DETAILS}]),
    "asks at the menu": (1, [], [FEE, FEE, "1", DETAILS]),
    "asks with the last detail": (1, [], ["1", FEE | DETAILS]),
    "asks while cancelling": (1, [], [{"intent": "cancel", "question": "Fee?"}]),
    "unclear at the menu, twice": (1, [], [{}, {}]),
    "vague time, twice": (1, [], ["1", VAGUE, VAGUE]),
    "danger late in the call": (1, [], ["1", {"problem": "leaking"}, {"is_urgent": True}]),
    "do not call, with a question": (1, [], ["1", {"do_not_call": True, "question": "Who are you?"}]),
}


def note(pg, mongo, state, visit_id):
    """What happened to the visit. Nothing about wording or the number of turns."""
    row = pg.execute(
        "SELECT v.status, v.problem, v.landmark, v.wanted_slot, v.wanted_day, c.do_not_call"
        " FROM visits v JOIN customers c ON c.id = v.customer_id WHERE v.id = %s", (visit_id,)
    ).fetchone()
    booking = pg.execute("SELECT slot, status FROM schedule WHERE visit_id = %s", (visit_id,)).fetchone()
    people = [[d["decision"], d["blocking"]] for d in mongo["decision_logs"].values()
              if d["sent_to_human"] and d["run_id"] == state["call_id"]]
    return {"outcome": state["outcome"], "visit": dict(row), "booking": booking and dict(booking), "to_person": sorted(people)}


def play(pg, mongo, visit_id, replies, extract, language, check=lambda *_: None):
    replies = iter(replies)
    said = []

    def customer(line):
        said.append(line)
        return next(replies, None)

    graph = CallGraph(pg, mongo, extract, fakes.answer).compile(InMemorySaver())
    state = call_customer(graph, visit_id, customer)
    check(said, state)
    return note(pg, mongo, state, visit_id)


def every_outcome(pg, *, language="english", words=None, only=None, check=lambda *_: None) -> dict:
    """`words` are the flags the model reports with every spoken reply, e.g. {"busy": "yes"}."""
    words, results = words or {}, {}

    def heard(found):
        spoken = "hinglish" if language == "hindi" else "english"
        return CustomerReply(**fakes.EMPTY | found | {"language": spoken} | words)

    for name, (visit_id, freed, script) in ({} if only == "cases" else CALLS).items():
        found = {f"reply {n}": reply for n, reply in enumerate(script) if isinstance(reply, dict)}
        replies = [f"reply {n}" if isinstance(reply, dict) else reply for n, reply in enumerate(script)]
        with pg.transaction(force_rollback=True):
            pg.execute("UPDATE customers SET language = %s", (language,))
            for other in freed:
                pg.execute("DELETE FROM schedule WHERE visit_id = %s", (other,))
            results[name] = play(pg, defaultdict(Collection), visit_id, replies, lambda _, text: heard(found[text]), language, check)

    if only != "calls":
        with pg.transaction(force_rollback=True):
            pg.execute("UPDATE customers SET language = %s", (language,))
            mongo = defaultdict(Collection)
            for case in CASES:
                results[f"case {case.name}"] = play(
                    pg, mongo, case.visit_id, case.replies,
                    lambda question, text: heard(fakes.hear(question, text).model_dump()), language, check)
            scheduler = ScheduleGraph(pg, mongo, lambda cases: Judgements(cases=[])).compile(InMemorySaver())
            run_schedule(scheduler, lambda waiting: {})
            rows = pg.execute((postgres.ROOT / "sql/queries.sql").read_text()).fetchall()
            results["schedule"] = [[r["technician"], r["slot"], r["customer"], r["action"]] for r in rows]
    return results


if __name__ == "__main__":
    with seeded_schema() as name, postgres.connect(name) as conn:
        BASELINE.write_text(json.dumps(every_outcome(conn), indent=1, ensure_ascii=False, default=str) + "\n")
