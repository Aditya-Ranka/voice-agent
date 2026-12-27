"""Plays the 8 test cases on the real system, checks each one and writes results/test_cases.md.

The customers' lines are fixed; everything else is real: both graphs, the models and the
databases. Two more calls make up the day's 10. Nobody answers the human review here, which
shows what happens by default. Run "cli plan" afterwards to make those decisions yourself.
"""

import json
from dataclasses import dataclass, field

from voice_agent.call_graph import call_customer, call_profile
from voice_agent.config import MODELS
from voice_agent.db import mongo, postgres
from voice_agent.profiles import describe
from voice_agent.schedule_graph import run_schedule

RESULTS = postgres.ROOT / "results/test_cases.md"


@dataclass(frozen=True)
class Case:
    name: str
    title: str
    visit_id: int
    replies: list[str | None]  # What the customer says, in order. After the last one, silence.
    outcome: str
    slot: str | None  # The slot they hold after the call. None means it was freed.
    kinds: list[str]  # How each reply must be saved.
    agent_says: list[str] = field(default_factory=list)
    to_human: bool = False


# In this order, because case 3 frees the slot that the last call asks for.
CASES = [
    Case("1", "Presses 7, then 1", 1, ["7", "1", "पानी लीक हो रहा है, शिव मंदिर के पास"],
         "confirmed", "9-11", ["wrong_key", "key", "speech"], ["समझ नहीं आया। कल की visit confirm करने के लिए 1"]),
    Case("1b", "Presses 7 twice", 9, ["7", "7"],
         "needs_human", "2-4", ["wrong_key", "wrong_key"], ["not confirmed until then"], to_human=True),
    Case("2", "Does not answer, twice", 2, [None],
         "no_answer", "11-1", ["no_answer", "no_answer"], to_human=True),
    Case("3", "Presses 1, then says they will not be home", 3, ["1", "Actually, I will not be home", "2"],
         "cancelled", None, ["key", "speech", "key"], ["I will not confirm that visit"]),
    Case("4", "Says \"Come sometime after lunch, maybe\"", 4,
         ["3", "Come sometime after lunch, maybe", "Pata nahi, dekhte hain"],
         "needs_human", "4-6", ["key", "speech", "speech"], ["Tomorrow after lunch I can offer"], to_human=True),
    Case("5", "Asks for a slot that is already full", 5,
         ["3", "Can you come 11 to 1 instead?", "Theek hai, purana time hi rakho. AC thanda nahi karta, City Mall ke paas"],
         "confirmed", "9-11", ["key", "speech", "speech"], ["11 am to 1 pm is full tomorrow"]),
    Case("6", "Reports a burning smell", 6, ["1", "Geyser se jalne ki smell aa rahi hai"],
         "urgent", "11-1", ["key", "speech"], ["switch बंद करके plug निकाल दें", "और 112 पर call करें"],
         to_human=True),
    Case("7", "Asks \"How much will the repair cost?\"", 7,
         ["How much will the repair cost?", "1", "AC is not cooling, near the post office"],
         "confirmed", "2-4", ["speech", "key", "speech"],
         ["The visit fee is Rs 299", "passing your question to a colleague"], to_human=True),
    Case("8", "Says \"Do not call me again\"", 8, ["Do not call me again"],
         "do_not_call", "11-1", ["speech"], ["We will not call you again"], to_human=True),
    Case("extra", "An ordinary change of time, in Hindi", 10,
         ["3", "दोपहर 2 से 4 के बीच आ जाइए। मशीन घूमती नहीं है, SBI बैंक के पास"],
         "confirmed", "2-4", ["key", "speech"]),
]


def run_cases(calls, schedule, pg, db) -> bool:
    """Run every case, then the schedule. Returns whether everything was as expected."""
    results = [run_case(calls, pg, db, case) for case in CASES]
    plan = run_schedule(schedule, lambda waiting: {})
    rows = pg.execute((postgres.ROOT / "sql/queries.sql").read_text()).fetchall()
    problems = check_schedule(rows)
    RESULTS.write_text(report(results, plan, rows, problems))
    print(f"Schedule: {'; '.join(problems) or 'as expected'}\nWritten to {RESULTS.relative_to(postgres.ROOT)}")
    return not problems and not any(result["problems"] for result in results)


def fresh(pg) -> bool:
    """Whether nobody has been called yet, for tomorrow's date."""
    booked = pg.execute(
        "SELECT count(*) AS n FROM schedule WHERE status = 'booked' AND visit_date = %s", (postgres.tomorrow(),)
    ).fetchone()["n"]
    return booked == 10 and not pg.execute("SELECT 1 FROM call_responses LIMIT 1").fetchone()


def run_case(calls, pg, db, case: Case) -> dict:
    lines, replies = [], iter(case.replies)

    def customer(line: str) -> str | None:
        reply = next(replies, None)
        lines.extend([("Agent", line), ("Customer", reply or "(silence)")])
        return reply

    try:
        state = call_customer(calls, case.visit_id, customer)
    except Exception as error:  # One broken case must not hide the others.
        state = {"outcome": "error", "reason": f"{type(error).__name__}: {error}", "say": "", "call_id": "none"}
    if state["say"]:
        lines.append(("Agent", state["say"]))

    booking = postgres.load_booking(pg, case.visit_id)
    kinds = pg.execute("SELECT kind FROM call_responses WHERE visit_id = %s ORDER BY created_at, turn", (case.visit_id,))
    result = {
        "case": case, "lines": lines, "outcome": state["outcome"], "reason": state["reason"],
        "slot": booking and booking["slot"], "kinds": [row["kind"] for row in kinds],
        "profile": describe(call_profile(state)),
        "handoffs": mongo.sent_to_human(db, state["call_id"]),
        "extracted": [d["extracted"] for d in db.extractions.find({"call_id": state["call_id"]}).sort("turn")],
    }
    result["problems"] = check(case, result)
    print(f"Case {case.name:<6}{'; '.join(result['problems']) or 'as expected':<14}{case.title}")
    return result


def check(case: Case, result: dict) -> list[str]:
    """What differs from the expected result. Empty means the case passed."""
    problems = [
        f"{name} was {result[name]}, expected {expected}"
        for name, expected in (("outcome", case.outcome), ("slot", case.slot), ("kinds", case.kinds))
        if result[name] != expected
    ]
    said = " ".join(text for who, text in result["lines"] if who == "Agent")
    problems += [f"the agent never said '{phrase}'" for phrase in case.agent_says if phrase not in said]
    if bool(result["handoffs"]) != case.to_human:
        problems.append("was sent to a person" if result["handoffs"] else "was not sent to a person")
    return problems


def check_schedule(rows: list[dict]) -> list[str]:
    """Only agreed visits may be sent, and no technician may be in two places."""
    names = {row["id"]: row["name"] for row in postgres.json_seed()["visits"]}
    agreed = {names[case.visit_id] for case in CASES if case.outcome == "confirmed"}
    sent = {row["customer"] for row in rows if row["action"] == "SEND"}
    problems = [f"SEND was {sorted(sent)}, expected {sorted(agreed)}"] if sent != agreed else []
    if len({(row["technician"], row["slot"]) for row in rows}) != len(rows):
        problems.append("a technician slot is used twice")
    return problems


def report(results: list[dict], plan: dict, rows: list[dict], problems: list[str]) -> str:
    out = [
        "# Results for the 8 test cases", "",
        f"Written by `uv run python -m voice_agent.cli cases`, for visits on {postgres.tomorrow()}.",
        f"Call model: `{MODELS['call']}`. Judge model: `{MODELS['judge']}`.",
        "The customers' lines are scripted. The graphs, models and databases are the real ones.", "",
        "| Case | Customer | Outcome | Slot after the call | Sent to a person | As expected |", "|---|---|---|---|---|---|",
    ]
    for r in results:
        out.append(f"| {r['case'].name} | {r['case'].title} | {r['outcome']} | {r['slot'] or 'freed'} |"
                   f" {'yes' if r['handoffs'] else 'no'} | {'; '.join(r['problems']) or 'yes'} |")
    for r in results:
        out += ["", f"## Case {r['case'].name}: {r['case'].title}", ""]
        out += [f"- **{who}:** {text}" for who, text in r["lines"]]
        out += ["", f"Result: **{r['outcome']}**. {r['reason']}", "", f"This call: {r['profile']}.", "", f"Replies saved as: {', '.join(r['kinds'])}."]
        for handoff in r["handoffs"]:
            holds = "the visit waits for them" if handoff["blocking"] else "the visit can go ahead"
            out += ["", f"Sent to a person ({holds}): {handoff['reason']}"]
        for extracted in r["extracted"]:
            known = {key: value for key, value in extracted.items() if value not in (None, False, "not_said")}
            out += ["", f"JSON (empty fields left out): `{json.dumps(known, ensure_ascii=False)}`"]
    out += [
        "", "## The schedule built from these calls", "",
        f"Check: {'; '.join(problems) or 'only agreed visits are marked SEND, and no slot is used twice'}."
        " Nobody has answered the human review yet.", "",
        "| Technician | Slot | Customer | Appliance | Action | Reason |", "|---|---|---|---|---|---|",
    ]
    out += [f"| {r['technician']} | {r['slot']} | {r['customer']} | {r['appliance']} | {r['action']} | {r['reason']} |"
            for r in rows]
    out += ["", "Not scheduled:", ""]
    out += [f"- {item['customer']}: {item['reason']}" for item in plan["left_out"]]
    return "\n".join(out) + "\n"
