"""The queue, the workers and the API, on the real PGMQ with a fake model."""

import time
from collections import defaultdict

import fakes
import pytest
from conftest import Collection, Crash, CrashingSaver, seeded_schema
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from voice_agent.api import create_app
from voice_agent.call_graph import CallGraph, run_call
from voice_agent.call_queue import CallQueue, Job
from voice_agent.db import postgres
from voice_agent.models import ModelsFailed
from voice_agent.worker import Worker, scripted_customer


@pytest.fixture(scope="module")
def place():
    """A temporary schema and queue. These tests need real commits, so nothing is rolled back."""
    with seeded_schema() as schema, postgres.connect(schema, autocommit=True) as conn:
        queue = CallQueue(conn, f"{schema}_calls")
        queue.setup()
        try:
            yield schema, queue
        finally:
            for name in (queue.name, queue.parked):
                conn.execute("SELECT pgmq.drop_queue(%s)", (name,))


class Shop:
    def __init__(self, schema, queue):
        self.schema, self.queue, self.pg = schema, queue, queue.conn
        self.mongo, self.saver = defaultdict(Collection), InMemorySaver()
        self.extract, self.customer = fakes.hear, scripted_customer()

    def graph(self):
        return CallGraph(self.pg, self.mongo, self.extract, fakes.answer).compile(self.saver)

    def worker(self, queue=None):
        return Worker(self.graph(), queue or self.queue, self.mongo, self.customer, retry_waits=(0, 0),
                      call_again_after=60)

    def rows(self, sql, *values):
        return self.pg.execute(sql, values).fetchall()

    def status(self, visit_id):
        return self.rows("SELECT status FROM schedule WHERE visit_id = %s", visit_id)[0]["status"]


@pytest.fixture
def shop(place):
    schema, queue = place
    postgres.seed(queue.conn, reset=True)
    queue.clear()
    queue.hidden_for = 30
    return Shop(schema, queue)


def test_a_day_is_queued_only_once(shop):
    assert [shop.queue.add_day(postgres.tomorrow()) for _ in range(2)] == [10, 0]


def test_a_finished_call_leaves_the_queue(shop):
    shop.queue.send(Job.new(1))
    assert shop.worker().work_once() and not shop.worker().work_once()
    assert shop.status(1) == "confirmed" and not any(shop.queue.counts().values())


def test_no_answer_queues_one_more_call_for_later(shop):
    shop.queue.send(Job.new(2))
    shop.worker().work_once()
    assert shop.queue.counts() == {"waiting": 0, "in_progress_or_delayed": 1, "parked": 0}
    assert shop.queue.add_day(postgres.tomorrow()) == 9  # Visit 2 is still waiting for its second call.
    [job] = shop.rows(f"SELECT message FROM pgmq.q_{shop.queue.name} WHERE vt > now()")
    assert job["message"]["attempt"] == 2


def test_an_error_is_retried_and_then_parked(shop):
    def broken(graph, job):
        raise ConnectionError("phone line down")

    shop.customer = broken
    shop.queue.send(Job.new(1))
    for _ in range(3):
        assert shop.queue.list_parked() == []
        shop.worker().work_once()
    [parked] = shop.queue.list_parked()
    assert "phone line down" in parked["reason"] and parked["tries"] == 3
    assert shop.status(1) == "unconfirmed"
    [log] = shop.mongo["decision_logs"].values()
    assert log["sent_to_human"] and log["decision"] == "parked"


def test_one_broken_call_does_not_stop_the_others(shop):
    shop.queue.send(Job.new(999))  # There is no such visit.
    shop.queue.send(Job.new(1))
    shop.worker().run(until_empty=True)
    assert shop.status(1) == "confirmed" and [p["visit_id"] for p in shop.queue.list_parked()] == [999]


def test_when_both_models_fail_the_call_is_parked_at_once(shop):
    def down(question, reply):
        raise ModelsFailed("down")

    shop.extract = down
    shop.queue.send(Job.new(1))
    shop.worker().work_once()
    assert [p["tries"] for p in shop.queue.list_parked()] == [1] and shop.status(1) == "unconfirmed"
    assert len(shop.mongo["decision_logs"]) == 1  # The call graph told a person; once is enough.


def test_parking_works_while_mongodb_is_down(shop):
    class Down:
        def __getitem__(self, name):
            raise ConnectionError("MongoDB is down")

    shop.mongo = Down()
    shop.queue.send(Job.new(1))
    shop.worker().run(until_empty=True)
    assert len(shop.queue.list_parked()) == 1


# --- Workers that die, or are slow ---


class Killed(BaseException):
    """Not an Exception, so the worker cannot handle it, like a real kill."""


def test_another_worker_continues_a_call_that_was_cut_off(shop):
    shop.queue.hidden_for = 1
    job = Job.new(1)
    shop.queue.send(job)
    lines = iter(["7", "1"])

    def cut_off(line):
        try:
            return next(lines)
        except StopIteration:
            raise Killed from None

    with pytest.raises(Killed):
        run_call(shop.graph(), 1, cut_off, call_id=shop.queue.take().call_id)
    assert not shop.worker().work_once()  # Still hidden
    time.sleep(1.2)
    assert shop.worker().work_once()
    saved = shop.rows("SELECT turn, reply FROM call_responses WHERE call_id = %s ORDER BY turn", job.call_id)
    assert [r["turn"] for r in saved] == [1, 2, 3] and [r["reply"] for r in saved][:2] == ["7", "1"]
    assert shop.status(1) == "confirmed" and len(shop.mongo["transcripts"]) == 1


def test_a_call_that_keeps_killing_its_worker_is_parked(shop):
    shop.queue.hidden_for = 0
    shop.queue.send(Job.new(1))
    for _ in range(3):
        shop.queue.take()
    shop.worker().work_once()
    assert "kept stopping" in shop.queue.list_parked()[0]["reason"]


def test_a_long_call_is_not_given_to_a_second_worker(shop):
    shop.queue.hidden_for = 1
    shop.queue.send(Job.new(8))
    taken = []

    def slow(graph, job):
        def reply(line):
            time.sleep(2.5)  # Much longer than a job stays hidden without renewal.
            taken.append(other.take())
            return "Do not call me again"
        return reply

    shop.customer = slow
    with postgres.connect(shop.schema, autocommit=True) as conn:
        other = CallQueue(conn, shop.queue.name)
        shop.worker().work_once()
    assert taken == [None] and shop.rows("SELECT do_not_call FROM customers WHERE id = 8")[0]["do_not_call"]


def test_a_locked_call_is_left_to_the_worker_that_has_it(shop):
    job = Job.new(1)
    with postgres.connect(shop.schema, autocommit=True) as conn:
        assert CallQueue(conn, shop.queue.name).lock(job.call_id)
        shop.queue.send(job)
        shop.worker().work_once()
        assert shop.rows("SELECT * FROM call_responses") == [] and shop.status(1) == "booked"


def test_a_repeated_job_for_a_finished_call_does_nothing(shop):
    job = Job.new(2)
    shop.queue.send(job)
    shop.worker().work_once()
    logs = dict(shop.mongo["decision_logs"])
    shop.queue.finish(job, Job.new(2, attempt=2))  # Already removed, so this adds no second follow-up.
    assert shop.queue.counts() == {"waiting": 0, "in_progress_or_delayed": 1, "parked": 0}
    shop.queue.clear()
    shop.queue.send(job)
    shop.worker().work_once()
    assert len(shop.rows("SELECT * FROM call_responses")) == 1 and shop.mongo["decision_logs"] == logs


# --- The API ---


def test_the_api_starts_follows_and_retries_calls(shop):
    with TestClient(create_app(shop.schema, "voice_agent_no_such_database", shop.queue.name)) as api:
        assert api.post("/calls").json() == {"queued": 10} and api.post("/calls").json() == {"queued": 0}
        assert api.get("/calls").json() == {
            "queue": {"waiting": 10, "in_progress_or_delayed": 0, "parked": 0}, "visits": {"booked": 10}
        }
        assert len(api.get("/schedule").json()) == 10 and api.get("/handoffs").json() == []

        shop.queue.park(shop.queue.take(), "phone line down")
        [parked] = api.get("/parked").json()
        assert parked["reason"] == "phone line down"
        retried = api.post(f"/parked/{parked['id']}/retry")
        assert retried.status_code == 202 and retried.json()["call_id"] != parked["call_id"]
        assert api.get("/parked").json() == [] and api.post(f"/parked/{parked['id']}/retry").status_code == 404


def test_a_worker_survives_a_call_that_comes_back_without_a_result(shop, monkeypatch):
    monkeypatch.setattr("voice_agent.worker.run_call", lambda *args, **more: {})
    shop.queue.send(Job.new(1))
    shop.worker().run(until_empty=True)
    assert "KeyError" in shop.queue.list_parked()[0]["reason"]


def test_a_call_survives_a_crash_at_every_single_save(shop):
    """Crash at the first save, then at the second, and so on, until a call gets through."""
    for saves in range(200):
        shop.saver, job = CrashingSaver(), Job.new(1)
        shop.pg.execute("UPDATE visits SET problem = NULL, landmark = NULL WHERE id = 1")  # As if never called.
        graph = shop.graph()

        def call():
            return run_call(graph, 1, shop.customer(graph, job), call_id=job.call_id)

        shop.saver.left = saves
        try:
            call()
            crashed = False
        except Crash:
            crashed = True
        shop.saver.left = None
        state = call()
        turns = shop.rows("SELECT turn FROM call_responses WHERE call_id = %s ORDER BY turn", job.call_id)
        assert state["outcome"] == "confirmed", f"after a crash at save {saves}"
        assert [r["turn"] for r in turns] == [1, 2, 3] and len(state["transcript"]) == 3
        if not crashed:
            break
    assert saves > 15 and not crashed


def test_setting_up_a_queue_that_exists_changes_nothing(shop):
    """Every start of the server or a worker does this. On our database, the tables of older queues
    no longer belonged to the extension, and then pgmq.create fails."""
    shop.queue.send(Job.new(1))
    shop.pg.execute(f"ALTER EXTENSION pgmq DROP TABLE pgmq.q_{shop.queue.name}")
    shop.queue.setup()
    assert shop.queue.take().visit_id == 1
