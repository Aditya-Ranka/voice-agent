"""Check each outside service on its own, so a failure points to one cause.

Usage: uv run python -m voice_agent.smoke [groq|postgres|mongo|langsmith|hindi ...]
"""

import asyncio
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import TypedDict

from voice_agent.config import MODELS, require
from voice_agent.models import structured_model
from voice_agent.prompts import reply_messages
from voice_agent.schemas import CustomerReply


def ask(job: str, text: str) -> tuple[CustomerReply, float]:
    start = time.perf_counter()
    reply = structured_model(job, CustomerReply, max_retries=5).invoke(
        reply_messages("Will tomorrow's repair visit suit you?", text)
    )
    return reply, time.perf_counter() - start


def check_groq() -> None:
    for job, name in MODELS.items():
        reply, seconds = ask(job, "Yes, please come tomorrow. My fridge is not cooling.")
        assert reply.intent == "confirm", f"{name} returned intent={reply.intent}"
        print(f"  {job}: {name} ok in {seconds:.1f}s")


def check_postgres() -> None:
    """Pause a graph on one connection and resume it on another, as after a crash."""
    import psycopg
    from langgraph.checkpoint.postgres import PostgresSaver
    from langgraph.graph import START, StateGraph
    from langgraph.types import Command, interrupt
    from psycopg.rows import dict_row

    class State(TypedDict):
        answer: str

    builder = StateGraph(State)
    builder.add_node("wait", lambda state: {"answer": interrupt("Press 1, 2 or 3")})
    builder.add_edge(START, "wait")
    schema = f"smoke_{uuid.uuid4().hex[:8]}"  # Temporary, so real tables are never touched.
    thread = {"configurable": {"thread_id": "smoke"}}

    def connect():
        conn = psycopg.connect(
            require("DATABASE_URL"), autocommit=True, row_factory=dict_row, connect_timeout=15
        )
        conn.execute(f"SET search_path TO {schema}")
        return conn

    with connect() as conn:
        version = conn.execute("SHOW server_version").fetchone()["server_version"]
        rows = conn.execute(
            "SELECT name FROM pg_available_extensions WHERE name IN ('vector', 'pgmq')"
        ).fetchall()
        print(f"  PostgreSQL {version}, extensions available: {sorted(r['name'] for r in rows)}")
        conn.execute(f"CREATE SCHEMA {schema}")
    try:
        with connect() as conn:
            saver = PostgresSaver(conn)
            saver.setup()
            builder.compile(checkpointer=saver).invoke({"answer": ""}, thread)
        with connect() as conn:
            result = builder.compile(checkpointer=PostgresSaver(conn)).invoke(Command(resume="1"), thread)
        assert result["answer"] == "1", result
        print("  graph paused, then resumed on a new connection")
    finally:
        with connect() as conn:
            conn.execute(f"DROP SCHEMA {schema} CASCADE")


def check_mongo() -> None:
    from pymongo import MongoClient

    with MongoClient(require("MONGODB_URI"), serverSelectionTimeoutMS=15000) as client:
        name = f"smoke_{uuid.uuid4().hex[:8]}"
        collection = client["voice_agent"][name]
        try:
            collection.insert_one({"call_id": "smoke", "turns": [{"who": "customer", "text": "हाँ"}]})
            assert collection.find_one({"turns.text": "हाँ"})["call_id"] == "smoke"
        finally:
            collection.drop()
        print(f"  MongoDB {client.server_info()['version']}: wrote, searched and removed a document")


def check_langsmith() -> None:
    from langsmith import Client, traceable, uuid7

    require("LANGSMITH_API_KEY")
    project, run_id = require("LANGSMITH_PROJECT"), str(uuid7())
    client = Client()

    @traceable(name="smoke-test", client=client, project_name=project, enabled=True)
    def traced() -> str:
        return "ok"

    traced(langsmith_extra={"run_id": run_id})
    client.flush()

    async def read_back() -> str:
        for _ in range(15):  # A trace takes a few seconds to become readable.
            try:
                project_id = str(client.read_project(project_name=project).id)
                run = await client.runs.retrieve(run_id, project_id=project_id, selects=["ID", "NAME"])
                return run.name
            except Exception as error:
                last = error
                await asyncio.sleep(2)
        raise RuntimeError(f"trace not readable after 30s: {type(last).__name__}: {str(last)[:200]}")

    print(f"  trace '{asyncio.run(read_back())}' sent and read back")


# (what the customer says, the fields that must come back)
HINDI_CASES = [
    ("हाँ, कल आ जाइए। वॉशिंग मशीन से पानी लीक हो रहा है, शिव मंदिर के पास।",
     {"intent": "confirm", "is_urgent": False}),
    ("Kal main ghar pe nahi rahunga", {"intent": "not_home"}),
    ("Lunch ke baad kabhi bhi aa jao, shayad",
     {"preferred_slot": None, "slot_is_vague": True}),
    ("Fridge se jalne ki smell aa rahi hai", {"is_urgent": True}),
    ("मिक्सर से धुआँ निकल रहा है", {"is_urgent": True}),
    ("Washing machine ko haath lagao toh current lagta hai", {"is_urgent": True}),
    ("Fridge se kharab khane ki badbu aa rahi hai", {"is_urgent": False}),
    ("मुझे दोबारा फ़ोन मत करना", {"do_not_call": True}),
]


def check_hindi() -> None:
    def run(job: str) -> str:
        lines, right, times = [], 0, []
        for text, expected in HINDI_CASES:
            try:
                reply, seconds = ask(job, text)
            except Exception as error:
                lines.append(f"    ERROR {type(error).__name__}: {str(error)[:160]} | {text}")
                continue
            times.append(seconds)
            wrong = {k: getattr(reply, k) for k, v in expected.items() if getattr(reply, k) != v}
            right += not wrong
            if wrong:
                lines.append(f"    got {wrong}, expected {expected} | {text}")
        average = sum(times) / len(times) if times else 0
        return "\n".join([f"  {MODELS[job]}: {right}/{len(HINDI_CASES)}, average {average:.1f}s", *lines])

    with ThreadPoolExecutor() as pool:  # Safe in parallel: Groq's limits are per model.
        print("\n".join(pool.map(run, MODELS)))


CHECKS = {
    "groq": check_groq,
    "postgres": check_postgres,
    "mongo": check_mongo,
    "langsmith": check_langsmith,
    "hindi": check_hindi,
}


def main() -> int:
    failed = False
    for name in sys.argv[1:] or CHECKS:
        print(name)
        try:
            CHECKS[name]()
        except Exception as error:
            failed = True
            print(f"  FAILED: {type(error).__name__}: {str(error)[:400]}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
