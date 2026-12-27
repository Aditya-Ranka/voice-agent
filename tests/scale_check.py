"""Runs real worker programs side by side, kills one, and writes results/scaling.md.

Run it with: uv run python tests/scale_check.py
Everything is real except the model and the customers, and it cleans up after itself.
"""

import os
import signal
import subprocess
import sys
import time
import uuid
from functools import partial

import fakes
from conftest import seeded_schema
from langgraph.checkpoint.postgres import PostgresSaver

from voice_agent.call_graph import CallGraph
from voice_agent.call_queue import CallQueue, Job
from voice_agent.db import mongo, postgres
from voice_agent.graphs import open_graph
from voice_agent.worker import Worker, scripted_customer

THINKING = 1.0  # Seconds before each customer reply.
HIDDEN_FOR = 5  # Seconds. 30 in normal use; shorter here, so that the check is quick.


def worker_program(schema: str, mongo_name: str, queue_name: str, name: str) -> None:
    graph_kind = partial(CallGraph, extract=fakes.hear, answer=fakes.answer)
    with (
        open_graph(graph_kind, schema, mongo_name) as graph, postgres.connect(schema, autocommit=True) as conn,
        mongo.client() as client,
    ):
        Worker(graph, CallQueue(conn, queue_name, HIDDEN_FOR), client[mongo_name], scripted_customer(THINKING),
               retry_waits=(1, 2), call_again_after=1, name=name).run(until_empty=True)


def scenario(title: str, workers: int, *, trouble: bool = False) -> dict:
    mongo_name = f"voice_agent_check_{uuid.uuid4().hex[:6]}"
    with seeded_schema() as schema, postgres.connect(schema, autocommit=True) as conn, mongo.client() as client:
        queue = CallQueue(conn, f"{schema}_calls")
        queue.setup()
        try:
            queue.add_day(postgres.tomorrow())
            if trouble:
                queue.send(Job.new(999))  # A job that can never work: there is no such visit.
            start = time.perf_counter()
            args = [sys.executable, __file__, "worker", schema, mongo_name, queue.name]
            running = [subprocess.Popen([*args, f"w{n}"], stdout=subprocess.PIPE, text=True)
                       for n in range(1, workers + 1)]
            killed = kill_during_a_call(conn, running[0]) if trouble else None
            output = "".join(process.communicate(timeout=100)[0] for process in running)
            seconds = time.perf_counter() - start
            return {"title": title, "seconds": seconds, "output": output, "killed": killed,
                    **outcome(conn, queue, client[mongo_name], killed)}
        finally:
            calls = [r["call_id"] for r in conn.execute("SELECT DISTINCT call_id FROM call_responses")]
            with postgres.connect("langgraph", autocommit=True) as saver_conn:
                for call_id in calls:
                    PostgresSaver(saver_conn).delete_thread(call_id)
            client.drop_database(mongo_name)
            for name in (queue.name, queue.parked):
                conn.execute("SELECT pgmq.drop_queue(%s)", (name,))


def kill_during_a_call(conn, process) -> str:
    """Wait until this worker has saved a reply of a longer call, then kill it without warning."""
    for line in process.stdout:
        call_id = line.split()[2].strip(",") if " took " in line else ""
        if not call_id.startswith(("visit1-", "visit3-", "visit4-", "visit5-", "visit7-")):
            continue
        for _ in range(100):
            if conn.execute("SELECT 1 FROM call_responses WHERE call_id = %s", (call_id,)).fetchone():
                os.kill(process.pid, signal.SIGKILL)
                return call_id
            time.sleep(0.05)
    raise RuntimeError("the worker ended before it could be killed")


def outcome(conn, queue, db, killed) -> dict:
    """What is left behind, and whether it is right."""
    visits = {r["status"]: r["n"] for r in conn.execute("SELECT status, count(*) AS n FROM schedule GROUP BY status")}
    unfinished = visits.get("booked", 0) + visits.get("held", 0)
    replies = conn.execute("SELECT call_id, array_agg(turn ORDER BY turn) AS turns FROM call_responses GROUP BY 1")
    gaps = [r["call_id"] for r in replies if r["turns"] != list(range(1, len(r["turns"]) + 1))]
    calls = conn.execute("SELECT count(DISTINCT call_id) AS n FROM call_responses").fetchone()["n"]
    parked = [job["visit_id"] for job in queue.list_parked()]
    problems = []
    if unfinished:
        problems.append(f"{unfinished} visits never got a result")
    if gaps:
        problems.append(f"turns missing in {gaps}")
    if db.transcripts.count_documents({}) != calls:
        problems.append("calls and transcripts do not match")
    if queue.counts()["waiting"] or queue.counts()["in_progress_or_delayed"]:
        problems.append("jobs are left in the queue")
    if killed and not db.transcripts.find_one({"_id": killed}):
        problems.append("the cut-off call was never finished")
    return {"calls": calls, "parked": parked, "problems": problems}


def main() -> int:
    runs = [
        scenario("1 worker", 1),
        scenario("3 workers", 3),
        scenario("3 workers: one killed during a call, one job that cannot work", 3, trouble=True),
    ]
    story = [line for line in runs[2]["output"].splitlines() if runs[2]["killed"] in line or "visit999" in line]
    out = [
        "# Scaling check", "",
        "Written by `uv run python tests/scale_check.py`. The queue, databases and worker programs are real."
        f" The model is a fake one and each simulated customer thinks for {THINKING:g} second per reply.", "",
        "| Run | Calls | Time | Parked | Check |", "|---|---|---|---|---|",
        *(f"| {r['title']} | {r['calls']} | {r['seconds']:.0f} s | {len(r['parked'])} |"
          f" {'; '.join(r['problems']) or 'as expected'} |" for r in runs),
        "", "The check: every visit has a result, no reply is missing or saved twice, every call has one transcript,"
        " and the queue is empty. PostgreSQL itself refuses to book a slot twice.", "",
        "## What happened to the cut-off call and the broken job", "",
        f"Worker w1 was killed (`kill -9`) during `{runs[2]['killed']}`.", "", "```", *story, "```", "",
        "This does not show that real calls speed up as much: Groq's free tier allows 10 requests a minute,"
        " however many workers there are.",
    ]
    (postgres.ROOT / "results/scaling.md").write_text("\n".join(out) + "\n")
    print("\n".join(out))
    return int(any(r["problems"] for r in runs) or runs[2]["parked"] != [999])


if __name__ == "__main__":
    if sys.argv[1:2] == ["worker"]:
        worker_program(*sys.argv[2:])
    else:
        sys.exit(main())
