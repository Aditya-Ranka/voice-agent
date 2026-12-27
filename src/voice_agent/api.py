"""The web API: start the calls, follow them, deal with the parked ones, and call by voice in the browser.

It has no login, so "cli serve" only listens on this computer.
"""

from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, model_validator

from voice_agent import clips, speech
from voice_agent.call_graph import CallGraph, answer_call, call_profile, start_call
from voice_agent.call_queue import CallQueue
from voice_agent.db import mongo, postgres
from voice_agent.graphs import open_graph
from voice_agent.messages import English

PAGES = Path(__file__).parent / "pages"
MAX_AUDIO = 5_000_000  # Bytes. 30 seconds from a browser is far less.


class NewCall(BaseModel):
    """About a visit, or about an enquiry for a new customer's first call."""

    visit_id: int | None = None
    enquiry_id: int | None = None
    attempt: Literal[1, 2] = 1

    @model_validator(mode="after")
    def about_one_thing(self):
        if (self.visit_id is None) == (self.enquiry_id is None):
            raise ValueError("Give a visit_id or an enquiry_id.")
        return self


class Reply(BaseModel):
    turn: int  # Which line this answers.
    text: str | None  # None means silence, or that the customer hung up.


def create_app(schema: str = "public", mongo_name: str = "voice_agent", queue_name: str = "calls",
               graph_kind=CallGraph) -> FastAPI:
    @contextmanager
    def open_queue():
        with postgres.connect(schema, autocommit=True) as conn:
            yield CallQueue(conn, queue_name)

    def queue():
        with open_queue() as opened:
            yield opened

    Queue = Annotated[CallQueue, Depends(queue)]

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        with open_queue() as opened:
            opened.setup()
        yield

    app = FastAPI(title="Voice AI agent", lifespan=lifespan)

    # Plain functions, not async: FastAPI runs them in threads, so a slow query blocks nobody.

    @app.post("/calls", status_code=202)
    def start_calls(calls: Queue) -> dict:
        """Queue a call for each of tomorrow's visits that nobody has called about."""
        return {"queued": calls.add_day(postgres.tomorrow())}

    @app.get("/calls")
    def progress(calls: Queue) -> dict:
        rows = calls.conn.execute(
            "SELECT status, count(*) AS n FROM schedule WHERE visit_date = %s GROUP BY status", (postgres.tomorrow(),)
        )
        return {"queue": calls.counts(), "visits": {row["status"]: row["n"] for row in rows}}

    @app.get("/parked")
    def parked(calls: Queue) -> list[dict]:
        """Calls that kept failing and wait for a person."""
        return calls.list_parked()

    @app.post("/parked/{job_id}/retry", status_code=202)
    def retry(job_id: int, calls: Queue) -> dict:
        """Call this customer again."""
        job = calls.retry_parked(job_id)
        if job is None:
            raise HTTPException(404, "No parked call has this ID.")
        return {"call_id": job.call_id}

    @app.get("/schedule")
    def schedule(calls: Queue) -> list[dict]:
        """Tomorrow's schedule by technician."""
        return calls.conn.execute((postgres.ROOT / "sql/queries.sql").read_text()).fetchall()

    @app.get("/handoffs")
    def handoffs() -> list[dict]:
        """Cases sent to a person, from MongoDB."""
        with mongo.client() as client:
            return [{"id": doc.pop("_id"), **doc} for doc in mongo.sent_to_human(client[mongo_name])]

    # --- A call by voice in the browser. Each request continues the call from its saved state. ---

    @app.get("/visits")
    def visits(calls: Queue) -> list[dict]:
        """Who can be called."""
        return calls.conn.execute(
            "SELECT v.id, c.name, v.appliance, s.slot, s.status FROM schedule s JOIN visits v ON v.id = s.visit_id"
            " JOIN customers c ON c.id = v.customer_id WHERE s.status <> 'provisional' ORDER BY v.id"
        ).fetchall()

    @app.post("/enquiries", status_code=201)
    def enquire(calls: Queue) -> dict:
        """Someone new asked about a repair. A real website or missed call would report it here."""
        return {"enquiry_id": postgres.new_enquiry(calls.conn)}

    @app.post("/browser-calls", status_code=201)
    def start(new: NewCall, calls: Queue) -> dict:
        if new.enquiry_id is not None:
            enquiry = postgres.load_enquiry(calls.conn, new.enquiry_id)
            if enquiry is None or enquiry["customer_id"]:
                raise HTTPException(404, "There is no open enquiry to call about.")
        elif postgres.load_booking(calls.conn, new.visit_id) is None:
            raise HTTPException(404, "This visit has no booking to call about.")
        with open_graph(graph_kind, schema, mongo_name) as graph:
            return shown(start_call(graph, new.visit_id, new.attempt, new.enquiry_id))

    @app.post("/browser-calls/{call_id}/reply")
    def reply(call_id: str, reply: Reply, calls: Queue) -> dict:
        if not calls.lock(call_id):  # Freed when this request's connection closes.
            raise HTTPException(409, "Still working on the last reply.")
        with open_graph(graph_kind, schema, mongo_name) as graph:
            state = answer_call(graph, call_id, reply.turn, reply.text)
        if state is None:
            raise HTTPException(404, "There is no such call.")
        return shown(state)

    @app.get("/browser-calls/{call_id}/speech")
    def line_as_speech(call_id: str) -> Response:
        """The agent's current line as audio. Takes no text, so it cannot be used to spend credits freely."""
        with open_graph(graph_kind, schema, mongo_name) as graph:
            state = graph.get_state({"configurable": {"thread_id": call_id}}).values
        if not state.get("say"):
            raise HTTPException(404, "There is nothing to say.")
        with speech_errors():
            return Response(speech.speak(state["say"], state.get("language", "english")), media_type="audio/mpeg")

    @app.post("/transcribe")
    def transcribe(audio: Audio) -> dict:
        with speech_errors():
            return {"text": speech.transcribe(*audio)}

    # --- Recording the clips for the speech test ---

    @app.get("/clips")
    def list_clips() -> list[dict]:
        return [{"id": c.id, "say": c.say, "hint": c.hint, "recorded": bool(clips.recording(c))} for c in clips.CLIPS]

    @app.put("/clips/{clip_id}", status_code=204)
    def save_clip(clip_id: str, audio: Audio) -> None:
        clip = next((c for c in clips.CLIPS if c.id == clip_id), None)
        if clip is None:
            raise HTTPException(404, "There is no such sentence.")
        clips.save(clip, *audio)

    # --- Pages ---

    @app.get("/", include_in_schema=False)
    def call_page() -> FileResponse:
        return FileResponse(PAGES / "call.html")

    @app.get("/record", include_in_schema=False)
    def record_page() -> FileResponse:
        return FileResponse(PAGES / "record.html")

    app.mount("/pages", StaticFiles(directory=PAGES))

    return app


async def audio_body(request: Request) -> tuple[bytes, str]:
    """The recording and its type. Asking for audio/* also stops other websites: browsers let them
    send only a few simple types to this computer without permission."""
    kind = request.headers.get("content-type", "")
    if not kind.startswith("audio/"):
        raise HTTPException(415, "Send audio.")
    body = b""
    async for part in request.stream():
        body += part
        if len(body) > MAX_AUDIO:
            raise HTTPException(413, "The recording is too long.")
    if not body:
        raise HTTPException(422, "The recording is empty.")
    return body, kind


Audio = Annotated[tuple[bytes, str], Depends(audio_body)]


@contextmanager
def speech_errors():
    try:
        yield
    except speech.SpeechFailed as error:
        raise HTTPException(502, str(error)) from error


def new_profile(state: dict) -> dict:
    """What a new customer's first call saved about them."""
    time = English.SPOKEN.get(state["slot"] or state.get("wanted_slot"))
    day = state.get("wanted_day") or ("Tomorrow" if state["slot"] else "Waiting list")
    return {
        "Name": state["customer"], "Language": state["language"].capitalize(), "Address": state["address"],
        "Landmark": state["landmark"], "Appliance": state["appliance"], "Problem": state["problem"],
        "Visit": ", ".join(part for part in (day, time) if part),
    }


def shown(state: dict) -> dict:
    """What the page needs to know about a call."""
    outcome = state.get("outcome")
    return {
        "call_id": state["call_id"], "visit_id": state["visit_id"], "enquiry_id": state.get("enquiry_id"),
        "attempt": state["attempt"], "new_customer": new_profile(state) if state.get("customer_id") else None,
        "turn": state["turn"], "say": state["say"], "language": state.get("language", "english"),
        "profile": call_profile(state), "outcome": outcome, "reason": state.get("reason") if outcome else None,
    }


app = create_app()
