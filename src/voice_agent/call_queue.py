"""The queue of calls to make: PGMQ, a job queue inside our PostgreSQL.

Taking a job hides it for a while instead of deleting it. If the worker dies, the job
reappears and another worker takes it. So a job can run twice, but a call cannot: its
steps are saved under the call ID, and the second run continues or skips them.
"""

import logging
import threading
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import date

from psycopg.types.json import Jsonb

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Job:
    visit_id: int
    call_id: str
    attempt: int = 1  # 2 is the second call after nobody answered.
    # Filled in by the queue
    msg_id: int = field(default=0, compare=False)
    tries: int = field(default=0, compare=False)  # How often a worker has taken this job.

    @staticmethod
    def new(visit_id: int, attempt: int = 1) -> "Job":
        return Job(visit_id, f"visit{visit_id}-try{attempt}-{uuid.uuid4().hex[:8]}", attempt)

    def message(self, **more) -> Jsonb:
        data = asdict(self)
        return Jsonb({key: data[key] for key in ("visit_id", "call_id", "attempt")} | more)


class CallQueue:
    """Needs a connection of its own, in autocommit mode."""

    def __init__(self, conn, name: str = "calls", hidden_for: int = 30):
        self.conn, self.name, self.parked = conn, name, f"{name}_parked"
        self.hidden_for = hidden_for  # Seconds until the job of a dead worker reappears.

    def setup(self) -> None:
        """Create the queues if needed. Safe to run from several programs at once."""
        with self.conn.transaction():
            self.conn.execute("SELECT pg_advisory_xact_lock(hashtext('voice_agent queue setup'))")
            self.conn.execute("CREATE EXTENSION IF NOT EXISTS pgmq")
            # pgmq.create can fail for a queue that exists, if its table no longer belongs to the extension.
            existing = {row["queue_name"] for row in self.conn.execute("SELECT queue_name FROM pgmq.meta")}
            for name in {self.name, self.parked} - existing:
                self.conn.execute("SELECT pgmq.create(%s)", (name,))

    def clear(self) -> None:
        for name in (self.name, self.parked):
            self.conn.execute("SELECT pgmq.purge_queue(%s)", (name,))

    def add_day(self, day: date) -> int:
        """Queue a call for every visit that nobody has called about. Repeating this adds nothing."""
        with self.conn.transaction():
            self.conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (self.name,))
            visits = self.conn.execute(
                "SELECT visit_id FROM schedule s WHERE visit_date = %s AND status = 'booked' AND NOT EXISTS"
                f" (SELECT FROM pgmq.q_{self.name} q WHERE (q.message->>'visit_id')::bigint = s.visit_id)"
                " ORDER BY slot, visit_id",
                (day,),
            ).fetchall()
            for visit in visits:
                self.send(Job.new(visit["visit_id"]))
        return len(visits)

    def send(self, job: Job, delay: int = 0) -> None:
        self.conn.execute("SELECT pgmq.send(%s, %s::jsonb, %s::integer)", (self.name, job.message(), delay))

    def take(self) -> Job | None:
        row = self.conn.execute("SELECT * FROM pgmq.read(%s, %s, 1)", (self.name, self.hidden_for)).fetchone()
        return Job(**row["message"], msg_id=row["msg_id"], tries=row["read_ct"]) if row else None

    def lock(self, call_id: str) -> bool:
        """False if another worker is still on this call. PostgreSQL frees the lock if that worker dies."""
        return self.conn.execute(
            "SELECT pg_try_advisory_lock(hashtextextended(%s, 0)) AS mine", (call_id,)
        ).fetchone()["mine"]

    def unlock(self, call_id: str) -> None:
        self.conn.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (call_id,))

    @contextmanager
    def keep_hidden(self, job: Job):
        """Renew our hold on the job during a long call. The connection is not used for anything else then."""
        done = threading.Event()

        def renew():
            while not done.wait(self.hidden_for / 3):
                try:
                    self.hide(job, self.hidden_for)
                except Exception as error:  # The lock still keeps other workers off this call.
                    log.warning("Could not renew the hold on %s: %s", job.call_id, error)
                    return

        thread = threading.Thread(target=renew, daemon=True)
        thread.start()
        try:
            yield
        finally:
            done.set()
            thread.join()

    def hide(self, job: Job, seconds: int) -> None:
        self.conn.execute("SELECT pgmq.set_vt(%s, %s::bigint, %s)", (self.name, job.msg_id, seconds))

    def finish(self, job: Job, next_job: Job | None = None, delay: int = 0) -> None:
        """Remove the job, and add the next one in the same transaction."""
        with self.conn.transaction():
            if self._delete(self.name, job.msg_id) and next_job:
                self.send(next_job, delay)

    def park(self, job: Job, reason: str) -> None:
        """Set the job aside for a person. The visit is not sent unless somebody decides so."""
        with self.conn.transaction():
            if self._delete(self.name, job.msg_id):
                self.conn.execute(
                    "SELECT pgmq.send(%s, %s::jsonb)", (self.parked, job.message(reason=reason, tries=job.tries))
                )
                self.conn.execute(
                    "UPDATE schedule SET status = 'unconfirmed', reason = %s"
                    " WHERE visit_id = %s AND status IN ('booked', 'held')",
                    (f"The call could not be completed: {reason}", job.visit_id),
                )

    def list_parked(self) -> list[dict]:
        rows = self.conn.execute(f"SELECT msg_id, enqueued_at, message FROM pgmq.q_{self.parked} ORDER BY msg_id")
        return [{"id": row["msg_id"], "parked_at": row["enqueued_at"], **row["message"]} for row in rows]

    def retry_parked(self, msg_id: int) -> Job | None:
        """Call again, as a new call. None if there is no such parked job."""
        with self.conn.transaction():
            row = self.conn.execute(
                f"SELECT message FROM pgmq.q_{self.parked} WHERE msg_id = %s FOR UPDATE", (msg_id,)
            ).fetchone()
            if not row or not self._delete(self.parked, msg_id):
                return None
            job = Job.new(row["message"]["visit_id"])
            self.send(job)
        return job

    def counts(self) -> dict[str, int]:
        return self.conn.execute(
            "SELECT count(*) FILTER (WHERE vt <= clock_timestamp()) AS waiting,"
            "       count(*) FILTER (WHERE vt > clock_timestamp()) AS in_progress_or_delayed,"
            f"      (SELECT count(*) FROM pgmq.q_{self.parked}) AS parked FROM pgmq.q_{self.name}"
        ).fetchone()

    def _delete(self, queue: str, msg_id: int) -> bool:
        return self.conn.execute("SELECT pgmq.delete(%s, %s::bigint) AS ok", (queue, msg_id)).fetchone()["ok"]
