"""Graph 2: build tomorrow's schedule once, after the calls.

    load_results -> judge -> human_review (pauses, only if needed) -> build_schedule -> save_decisions

The rules decide which cases a person must see. The judge model can add cases, but it can
never clear one. A case nobody reviews is never sent out.
"""

import logging
import uuid
from collections.abc import Callable
from datetime import date
from typing import TypedDict

import langsmith
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from voice_agent.danger import mentions_danger
from voice_agent.db import mongo, postgres
from voice_agent.models import ModelsFailed, ask
from voice_agent.prompts import judge_messages
from voice_agent.schemas import Judgements
from voice_agent.solver import SLOTS, Job, Technician, solve

log = logging.getLogger(__name__)

ACTIONS = {"send", "remove", *(f"move {slot}" for slot in SLOTS)}


class ScheduleState(TypedDict, total=False):
    run_id: str
    day: str
    cases: list[dict]
    judge_error: str | None
    review: dict[str, str]  # Case ID to one of ACTIONS. A case left out was not decided.
    left_out: list[dict]


def judge_cases(cases: list[dict]) -> Judgements:
    return ask("judge", Judgements, judge_messages(cases))


class ScheduleGraph:
    def __init__(self, pg, mongo_db, judge: Callable[[list[dict]], Judgements] = judge_cases):
        self.pg, self.mongo, self.ask_judge = pg, mongo_db, judge

    # --- Steps ---

    def load_results(self, state: ScheduleState) -> dict:
        day = date.fromisoformat(state["day"])
        visits = [
            {"id": f"V{v['id']}", "visit_id": v["id"], "customer": v["name"], "appliance": v["appliance"],
             "problem": v["problem"], "slot": v["slot"], "wanted_slot": v["wanted_slot"], "status": v["status"],
             "result": v["reason"], "customer_said": v["replies"] or []}
            for v in postgres.load_visits(self.pg, day)
        ]
        waiting = [
            {"id": f"W{w['id']}", "visit_id": None, "customer": w["name"], "appliance": w["appliance"],
             "problem": w["problem"], "status": "waiting", "result": f"On the waiting list for {w['days']} days."}
            for w in postgres.load_waiting(self.pg, day)
        ]
        return {"cases": visits + waiting}

    def judge(self, state: ScheduleState) -> dict:
        """Rate every case, then pick the ones a person must see."""
        ratings, error = {}, None
        if state["cases"]:
            try:
                ratings = {r.case_id: r for r in self.ask_judge(state["cases"]).cases}
            except ModelsFailed as failure:  # The rules below still protect every case.
                error = str(failure)
                log.warning("The judge model failed, so only the fixed rules were used: %s", error)
        cases = [case | needs_review(case, ratings.get(case["id"])) for case in state["cases"]]
        for case in cases:
            if case["why"]:
                mongo.log_decision(
                    self.mongo, state["run_id"], f"review-{case['id']}", visit_id=case["visit_id"],
                    decision="sent_for_review", reason=case["why"], sent_to_human=True, blocking=case["blocking"],
                )
        return {"cases": cases, "judge_error": error}

    def human_review(self, state: ScheduleState) -> dict:
        """Pause for a person. Nothing else happens here, because this step restarts when resumed."""
        answers = interrupt([case for case in state["cases"] if case["why"]])["answers"]
        return {"review": {case_id: action for case_id, action in answers.items() if action in ACTIONS}}

    def build_schedule(self, state: ScheduleState) -> dict:
        """Read, solve and write in one transaction.

        The review may take hours, so this reads the bookings again and locks them: a call
        that finished meanwhile is respected, and none can change a slot while we solve.
        """
        day = date.fromisoformat(state["day"])
        review, cases = state.get("review", {}), {case["id"]: case for case in state["cases"]}
        jobs, bookings, waiting_jobs, left_out = [], {}, {}, []

        with self.pg.transaction():
            self.pg.execute("LOCK TABLE schedule IN EXCLUSIVE MODE")
            technicians = postgres.load_technicians(self.pg, day)
            names = {t["id"]: t["name"] for t in technicians}

            for visit in postgres.load_visits(self.pg, day):
                case_id = f"V{visit['id']}"
                action, case = review.get(case_id), cases.get(case_id, {})
                if action == "remove":
                    self.pg.execute("UPDATE visits SET status = 'cancelled' WHERE id = %s", (visit["id"],))
                    left_out.append(note(case_id, visit, "removed", "Removed by a person.", person=False))
                    continue
                status, reason = visit_status(visit, action, case)
                wish = action.removeprefix("move ") if action and action.startswith("move ") else None
                if status == "unconfirmed" and not (action or visit["do_not_call"] or case.get("danger")):
                    wish = visit["wanted_slot"]  # They asked for a full slot and never settled.
                wish = None if wish == visit["slot"] else wish
                jobs.append(Job(case_id, visit["appliance"], visit["slot"], visit["technician_id"], wish))
                bookings[case_id] = visit | {"status": status, "reason": reason, "wish": wish, "action": action}

            for person in postgres.load_waiting(self.pg, day):
                case_id = f"W{person['id']}"
                action, case = review.get(case_id), cases.get(case_id, {})
                if action == "remove":
                    self.pg.execute("DELETE FROM waiting_list WHERE id = %s", (person["id"],))
                    left_out.append(note(case_id, person, "removed", "Removed by a person.", person=False))
                elif case.get("blocking") and not action:
                    left_out.append(note(case_id, person, "held_back", case["why"], person=True))
                else:
                    slot = action.removeprefix("move ") if action and action.startswith("move ") else None
                    jobs.append(Job(case_id, person["appliance"], wish=slot))
                    waiting_jobs[case_id] = person

            plan = solve(jobs, [Technician(t["id"], frozenset(t["skills"]), frozenset(t["slots"])) for t in technicians])

            rows = []
            for case_id, visit in bookings.items():
                if case_id not in plan:
                    left_out.append(note(case_id, visit, "not_placed", "No technician can do this visit.", person=True))
                    continue
                technician_id, slot = plan[case_id]
                status, reason = placed_visit(visit, technician_id, slot, names)
                rows.append({"visit_id": visit["id"], "technician_id": technician_id, "slot": slot,
                             "status": status, "reason": reason})
            for case_id, person in waiting_jobs.items():
                if case_id in plan:
                    technician_id, slot = plan[case_id]
                    rows.append({
                        "visit_id": postgres.visit_for_waiting(self.pg, person), "technician_id": technician_id,
                        "slot": slot, "status": "provisional",
                        "reason": f"From the waiting list after {person['days']} days:"
                                  f" {names[technician_id]} repairs this and is free.",
                    })
                elif any(person["appliance"] in t["skills"] for t in technicians):
                    left_out.append(note(case_id, person, "still_waiting", "No suitable slot is free.", person=False))
                else:
                    reason = f"No technician repairs a {person['appliance']}."
                    left_out.append(note(case_id, person, "not_placed", reason, person=True))
            postgres.replace_schedule(self.pg, day, rows)
        return {"left_out": left_out}

    def save_decisions(self, state: ScheduleState) -> dict:
        """Log one decision, with its reason, for every visit and everyone left out."""
        for visit in postgres.load_visits(self.pg, date.fromisoformat(state["day"])):
            waits = visit["status"] == "unconfirmed"
            mongo.log_decision(
                self.mongo, state["run_id"], f"result-V{visit['id']}", visit_id=visit["id"],
                decision=visit["status"], reason=visit["reason"], sent_to_human=waits, blocking=waits,
            )
        for item in state["left_out"]:
            mongo.log_decision(
                self.mongo, state["run_id"], f"result-{item['id']}",
                visit_id=int(item["id"][1:]) if item["id"].startswith("V") else None,
                decision=item["decision"], reason=f"{item['customer']}: {item['reason']}",
                sent_to_human=item["person"], blocking=item["person"],
            )
        return {}

    # --- Wiring ---

    def compile(self, checkpointer):
        graph = StateGraph(ScheduleState)
        for step in (self.load_results, self.judge, self.human_review, self.build_schedule, self.save_decisions):
            graph.add_node(step.__name__, step)
        graph.add_edge(START, "load_results")
        graph.add_edge("load_results", "judge")
        graph.add_conditional_edges("judge", route_review, ["human_review", "build_schedule"])
        graph.add_edge("human_review", "build_schedule")
        graph.add_edge("build_schedule", "save_decisions")
        graph.add_edge("save_decisions", END)
        return graph.compile(checkpointer=checkpointer)


def route_review(state: ScheduleState) -> str:
    return "human_review" if any(case["why"] for case in state["cases"]) else "build_schedule"


# --- Rules ---


def needs_review(case: dict, rating) -> dict:
    """Why a person must see this case, if they must. `blocking` means: do not send until they decide."""
    danger = mentions_danger(" ".join([case["problem"] or "", *case.get("customer_said", [])]))
    danger = danger or bool(rating and rating.urgency == "high")
    rule = {
        "booked": "This customer has not been called yet.",
        "held": "The call was cut off before it finished.",
        "unconfirmed": case["result"],
    }.get(case["status"])
    if danger and not rule:
        rule = "Possible danger."
    why = [rule] if rule else []
    # A rule's reason is enough by itself. The judge's is added for danger, or when only it has doubts.
    if rating and (danger or not (rule or rating.clear)):
        why.append(f"Judge: {rating.reason}")
    return {"why": " ".join(why), "blocking": bool(rule), "danger": danger,
            "urgency": rating.urgency if rating else None}


def visit_status(visit: dict, action: str | None, case: dict) -> tuple[str, str]:
    if action == "send":
        # Keep the earlier reason: the technician must still see, say, a burning smell.
        earlier = (visit["reason"] or "").removeprefix("Approved by a person. Earlier: ")
        return "confirmed", "Approved by a person." + (f" Earlier: {earlier}" if earlier else "")
    if visit["status"] in ("confirmed", "provisional"):
        return ("unconfirmed", case["why"]) if case.get("blocking") else (visit["status"], visit["reason"])
    return "unconfirmed", visit["reason"] or case.get("why") or "Nobody has confirmed this visit."


def placed_visit(visit: dict, technician_id: int, slot: str, names: dict[int, str]) -> tuple[str, str]:
    """The final status and one-line reason for a booked visit."""
    if slot != visit["slot"]:
        why = f"Moved to {slot} by a person" if visit["action"] else f"Asked for {slot}, which became free"
        return "provisional", f"{why}. Confirm with the customer first."
    reason = visit["reason"]
    no_room = f" Could not move to {visit['wish']}: no suitable technician is free."
    if visit["wish"] and no_room not in reason:  # It may be there from an earlier run.
        reason += no_room
    if technician_id != visit["technician_id"]:
        reason += f" Now {names[technician_id]}, to make room for another visit."
    return visit["status"], reason


def note(case_id: str, who: dict, decision: str, reason: str, *, person: bool) -> dict:
    return {"id": case_id, "customer": who["name"], "decision": decision, "reason": reason, "person": person}


# --- Running it ---


def run_schedule(graph, get_review: Callable[[list[dict]], dict[str, str]], *, run_id: str | None = None) -> dict:
    """Build tomorrow's schedule. Pass the run_id of an unfinished run to continue it."""
    day = postgres.tomorrow().isoformat()
    run_id = run_id or f"schedule-{day}-{uuid.uuid4().hex[:8]}"
    config = {"configurable": {"thread_id": run_id}}
    saved = graph.get_state(config)
    if saved.values and not saved.next:
        return saved.values
    start = None if saved.values else {"run_id": run_id, "day": day}
    with langsmith.trace("schedule", inputs={"day": day}, metadata={"thread_id": run_id}) as trace:
        state = graph.invoke(start, config)
        while "__interrupt__" in state:
            answers = get_review(state["__interrupt__"][0].value)
            state = graph.invoke(Command(resume={"answers": answers}), config)
        trace.end(outputs={"cases": len(state["cases"]), "left_out": state["left_out"]})
    return state
