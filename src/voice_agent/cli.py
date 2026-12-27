"""Commands for running the project: uv run python -m voice_agent.cli --help"""

import argparse
import os
import sys

from psycopg.errors import DuplicateObject, DuplicateTable

from voice_agent import cases, clips, profiles, rag
from voice_agent.call_graph import CallFailed, CallGraph, call_customer, call_profile, run_call
from voice_agent.call_queue import CallQueue
from voice_agent.db import mongo, postgres
from voice_agent.graphs import open_graph
from voice_agent.schedule_graph import ACTIONS, ScheduleGraph, run_schedule
from voice_agent.worker import Worker, scripted_customer


def type_reply(line: str) -> str | None:
    print(f"\nAgent: {line}")
    return input("You (Enter for silence): ") or None


def seed(reset: bool, demo: bool) -> int:
    with postgres.connect() as conn:
        try:
            day = postgres.seed(conn, reset=reset, demo=demo)
        except (DuplicateObject, DuplicateTable):
            print("The tables already exist. Add --reset to delete them and start again.")
            return 1
    if reset:  # Queued calls would point at visits that are gone.
        with postgres.connect(autocommit=True) as conn:
            queue = CallQueue(conn)
            queue.setup()
            queue.clear()
    print(f"Loaded the mock data for {day}." + (" One slot is free for a new customer." if demo else ""))
    return index_faq()


def index_faq() -> int:
    with postgres.connect() as conn:
        print(f"Stored {rag.index(conn)} FAQ and price list entries.")
    return 0


def ask_faq(question: str) -> int:
    with postgres.connect() as conn:
        for row in rag.search(conn, question):
            print(f"  {row['similarity']:.2f}  {row['title']}")
        found = rag.answer(conn, question)
    print(f"Answer: {found.text or 'not known'}\nPassed to a person: {'no' if found.complete else 'yes'}")
    return 0


def call(visit_id: int | None, resume: str | None) -> int:
    """Without a visit, the call is a new customer's first one."""
    enquiry_id = None
    if visit_id is None and not resume:
        with postgres.connect() as conn:
            enquiry_id = postgres.new_enquiry(conn)
    with open_graph(CallGraph) as graph:
        try:
            if resume:
                state = run_call(graph, visit_id, type_reply, call_id=resume)
            else:
                state = call_customer(graph, visit_id, type_reply, enquiry_id)
        except CallFailed as error:
            print(f"\nAgent: {error.say}\n\nThe call failed and was passed to a person. {error}")
            return 1
    if state["say"]:
        print(f"\nAgent: {state['say']}")
    print(f"\nOutcome: {state['outcome']}. {state['reason']}\nThis call: {profiles.describe(call_profile(state))}"
          f"\nCall ID: {state['call_id']}")
    return 0


def type_review(cases: list[dict]) -> dict[str, str]:
    """Ask the person at the office about each case."""
    print(f"\n{len(cases)} cases need a person. For each, type: send, remove, move 2-4 (or another slot),"
          " or Enter to leave it undecided.")
    answers = {}
    for case in cases:
        print(f"\n{case['id']}  {case['customer']}, {case['appliance']}, {case.get('slot') or 'no slot yet'}"
              f"  [{'WILL NOT BE SENT until decided' if case['blocking'] else 'please check'}]\n    {case['why']}")
        while (action := input("Decision: ").strip().lower()) and action not in ACTIONS:
            print("Please type send, remove, move 9-11, move 11-1, move 2-4 or move 4-6, or press Enter.")
        if action:
            answers[case["id"]] = action
    return answers


def plan(resume: str | None) -> int:
    with open_graph(ScheduleGraph) as graph:
        state = run_schedule(graph, type_review, run_id=resume)
    print(f"\nRun ID: {state['run_id']}\n")
    schedule()
    for item in state["left_out"]:
        print(f"Not scheduled: {item['customer']}. {item['reason']}{' Passed to a person.' if item['person'] else ''}")
    return 0


def test_cases() -> int:
    with (
        open_graph(CallGraph) as calls, open_graph(ScheduleGraph) as scheduler,
        postgres.connect(autocommit=True) as pg, mongo.client() as client,
    ):
        if not cases.fresh(pg):
            print("The tables already hold calls, or are for another day. Run 'seed --reset' first.")
            return 1
        return 0 if cases.run_cases(calls, scheduler, pg, client["voice_agent"]) else 1


def handoffs() -> int:
    with mongo.client() as client:
        for doc in mongo.sent_to_human(client["voice_agent"]):
            print(f"{'BLOCKING' if doc['blocking'] else 'question':<10}visit {doc['visit_id'] or '-':<4}"
                  f"{doc['decision']:<20}{doc['reason']}")
    return 0


def serve(port: int) -> int:
    import uvicorn  # Here, so that the other commands do not wait for it to load.

    uvicorn.run("voice_agent.api:app", host="127.0.0.1", port=port)
    return 0


def worker(seconds: float, until_empty: bool) -> int:
    with (
        open_graph(CallGraph) as graph, postgres.connect(autocommit=True) as conn, mongo.client() as client,
    ):
        queue = CallQueue(conn)
        queue.setup()
        name = f"worker {os.getpid()}"
        print(f"[{name}] ready. Press Ctrl+C to stop; an unfinished call is continued by the next worker.")
        try:
            Worker(graph, queue, client["voice_agent"], scripted_customer(seconds), name=name).run(until_empty)
        except KeyboardInterrupt:
            print(f"\n[{name}] stopped.")
    return 0


def schedule() -> int:
    with postgres.connect() as conn:
        for row in conn.execute((postgres.ROOT / "sql/queries.sql").read_text()):
            print(f"{row['technician']:<14}{row['slot']:<6}{row['customer']:<16}{row['appliance']:<17}"
                  f"{row['action']:<15}{row['reason'] or ''}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="voice_agent.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    seed_args = commands.add_parser("seed", help="create the tables and load the mock data for tomorrow")
    seed_args.add_argument("--reset", action="store_true", help="first delete the project's tables, their data and the queued calls")
    seed_args.add_argument("--demo", action="store_true", help="leave out visit 10, so that a new customer can take its slot")
    call_args = commands.add_parser("call", help="play the customer in a text call")
    call_args.add_argument("visit_id", type=int, nargs="?", help="1 to 10")
    call_args.add_argument("--new", action="store_true", help="play a new customer, who has no visit yet")
    call_args.add_argument("--resume", metavar="CALL_ID", help="continue a call that was cut off")
    commands.add_parser("faq", help="store the FAQ and price list again, after editing them")
    ask_args = commands.add_parser("ask", help="ask the FAQ and price list a question")
    ask_args.add_argument("question")
    plan_args = commands.add_parser("plan", help="build tomorrow's schedule, after the calls")
    plan_args.add_argument("--resume", metavar="RUN_ID", help="continue a run that was stopped")
    commands.add_parser("cases", help="run the 8 test cases and write results/test_cases.md")
    commands.add_parser("handoffs", help="list the cases sent to a person, from MongoDB")
    serve_args = commands.add_parser("serve", help="start the web API and the browser voice call")
    serve_args.add_argument("--port", type=int, default=8000)
    worker_args = commands.add_parser("worker", help="take calls from the queue, with simulated customers")
    worker_args.add_argument("--reply-seconds", type=float, default=0, help="how long each customer thinks")
    worker_args.add_argument("--until-empty", action="store_true", help="stop when no calls are left")
    commands.add_parser("clips", help="test the speech recognition on the clips recorded at /record")
    commands.add_parser("profiles", help="test whether the model hears busy, confused and frustrated customers")
    commands.add_parser("schedule", help="show tomorrow's schedule by technician")
    args = parser.parse_args()

    if args.command == "seed":
        return seed(args.reset, args.demo)
    if args.command == "call":
        if args.new == (args.visit_id is not None) and not args.resume:
            parser.error("give a visit ID, --new or --resume")
        return call(args.visit_id, args.resume)
    if args.command == "faq":
        return index_faq()
    if args.command == "ask":
        return ask_faq(args.question)
    if args.command == "plan":
        return plan(args.resume)
    if args.command == "cases":
        return test_cases()
    if args.command == "serve":
        return serve(args.port)
    if args.command == "worker":
        return worker(args.reply_seconds, args.until_empty)
    if args.command == "handoffs":
        return handoffs()
    if args.command == "clips":
        return clips.run()
    if args.command == "profiles":
        return profiles.run()
    return schedule()


if __name__ == "__main__":
    sys.exit(main())
