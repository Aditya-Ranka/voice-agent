"""Takes calls from the queue, one at a time. Start several workers for more calls at once.

    call finished          -> remove the job
    nobody answered        -> remove the job and queue one more call, for later
    both models failed     -> park it: the call graph has already told a person
    any other error        -> try again after a longer and longer wait, then park it
    the worker dies        -> the job reappears and another worker continues the call
"""

import logging
import time
from collections.abc import Callable

from voice_agent.call_graph import CallFailed, run_call
from voice_agent.call_queue import CallQueue, Job
from voice_agent.cases import CASES
from voice_agent.db import mongo

log = logging.getLogger(__name__)

RETRY_WAITS = (10, 60)  # Seconds before the second and third try. After that, the job is parked.
CALL_AGAIN_AFTER = 60  # Seconds. A real service would wait longer.


class Worker:
    def __init__(self, graph, queue: CallQueue, mongo_db, customer: Callable, *, retry_waits=RETRY_WAITS,
                 call_again_after: int = CALL_AGAIN_AFTER, name: str = "worker"):
        self.graph, self.queue, self.mongo, self.customer = graph, queue, mongo_db, customer
        self.retry_waits, self.call_again_after, self.name = retry_waits, call_again_after, name

    def run(self, until_empty: bool = False) -> None:
        while True:
            if not self.work_once():
                counts = self.queue.counts()
                if until_empty and not counts["waiting"] and not counts["in_progress_or_delayed"]:
                    return
                time.sleep(0.5)

    def work_once(self) -> bool:
        """Handle one job. False if there was none to take."""
        job = self.queue.take()
        if job is None:
            return False
        if not self.queue.lock(job.call_id):
            return True  # Another worker is still on this call. The job stays hidden for now.
        try:
            self.handle(job)
        finally:
            self.queue.unlock(job.call_id)
        return True

    def handle(self, job: Job) -> None:
        self.say(f"took {job.call_id}" + (f", try {job.tries}" if job.tries > 1 else ""))
        if job.tries > len(self.retry_waits) + 1:  # Every earlier worker died before it could park this.
            return self.park(job, "Workers kept stopping during this call.")
        try:
            with self.queue.keep_hidden(job):
                state = run_call(self.graph, job.visit_id, self.customer(self.graph, job),
                                 attempt=job.attempt, call_id=job.call_id)
            outcome = state["outcome"]
        except CallFailed as error:
            self.queue.park(job, str(error))
            self.say(f"parked {job.call_id}: {error}")
        except Exception as error:
            reason = f"{type(error).__name__}: {error}"
            if job.tries > len(self.retry_waits):
                return self.park(job, reason)
            wait = self.retry_waits[job.tries - 1]
            self.queue.hide(job, wait)
            self.say(f"will retry {job.call_id} in {wait}s: {reason}")
        else:
            again = outcome == "no_answer" and job.attempt == 1
            self.queue.finish(job, Job.new(job.visit_id, attempt=2) if again else None, self.call_again_after)
            self.say(f"finished {job.call_id}: {outcome}")

    def park(self, job: Job, reason: str) -> None:
        self.queue.park(job, reason)
        self.say(f"parked {job.call_id}: {reason}")
        try:
            mongo.log_decision(self.mongo, job.call_id, "parked", visit_id=job.visit_id, decision="parked",
                               reason=reason, sent_to_human=True, blocking=True)
        except Exception as error:  # MongoDB may be the reason. The parked list still has the job.
            log.warning("Could not log the parked call %s: %s", job.call_id, error)

    def say(self, text: str) -> None:
        print(f"[{self.name}] {text}", flush=True)


def scripted_customer(seconds: float = 0) -> Callable:
    """Simulated customers, with the lines from the test cases. `seconds` is their thinking time."""
    scripts = {case.visit_id: case.replies for case in CASES}

    def customer(graph, job: Job) -> Callable[[str], str | None]:
        script = scripts.get(job.visit_id, [])

        def reply(line: str) -> str | None:
            time.sleep(seconds)
            # The saved call knows how far it is, so this also works after a crash.
            turn = graph.get_state({"configurable": {"thread_id": job.call_id}}).values["turn"]
            return script[turn] if turn < len(script) else None  # After the last line, silence.

        return reply

    return customer
