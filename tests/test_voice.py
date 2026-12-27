"""The voice call: Sarvam is replaced by a fake, the databases are real."""

import base64
import uuid
from functools import partial

import fakes
import httpx
import pytest
from conftest import seeded_schema
from fastapi.testclient import TestClient
from langgraph.checkpoint.postgres import PostgresSaver

from voice_agent import clips, messages, speech
from voice_agent.api import create_app
from voice_agent.call_graph import CallGraph, spoken_key
from voice_agent.call_queue import CallQueue
from voice_agent.db import mongo, postgres
from voice_agent.models import ModelsFailed
from voice_agent.schemas import NewCustomerReply

# --- Sarvam ---


@pytest.fixture
def sarvam(monkeypatch):
    """Answers with the given responses in turn, and records what was sent."""
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    monkeypatch.setattr(speech.time, "sleep", lambda seconds: None)
    speech.speak.cache_clear()
    sent, answers = [], []

    def post(url, **request):
        sent.append((url, request))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer[0], json=answer[1], request=httpx.Request("POST", url))

    monkeypatch.setattr(speech.httpx, "post", post)
    yield sent, answers
    speech.speak.cache_clear()


def test_a_recording_becomes_text(sarvam):
    sent, answers = sarvam
    answers.append((200, {"transcript": " हाँ, कल आ जाइए। "}))
    assert speech.transcribe(b"sound", "audio/webm;codecs=opus") == "हाँ, कल आ जाइए।"
    [(url, request)] = sent
    assert url.endswith("/speech-to-text") and request["headers"] == {"api-subscription-key": "test-key"}
    assert request["files"]["file"] == ("reply.webm", b"sound", "audio/webm")


def test_a_line_becomes_sound_and_a_repeated_line_is_not_paid_for_again(sarvam):
    sent, answers = sarvam
    answers.append((200, {"audios": [base64.b64encode(b"mp3").decode()]}))
    assert speech.speak("Hello") == speech.speak("Hello") == b"mp3" and len(sent) == 1


def test_each_language_is_read_out_as_itself(sarvam):
    sent, answers = sarvam
    answers += [(200, {"audios": [base64.b64encode(b"mp3").decode()]})] * 2
    speech.speak("299", "hindi"), speech.speak("299", "english")
    assert [request["json"]["language_code"] for _, request in sent] == ["hi-IN", "en-IN"]


@pytest.mark.parametrize("trouble", [(429, {}), (503, {}), httpx.ConnectError("offline")])
def test_passing_trouble_gets_one_retry(sarvam, trouble):
    sent, answers = sarvam
    answers += [trouble, (200, {"transcript": "yes"})]
    assert speech.transcribe(b"sound", "audio/webm") == "yes"
    answers += [trouble, trouble]
    with pytest.raises(speech.SpeechFailed):
        speech.transcribe(b"sound", "audio/webm")
    assert len(sent) == 4


def test_a_wrong_key_is_not_retried_and_a_missing_key_is_explained(sarvam, monkeypatch):
    sent, answers = sarvam
    answers.append((403, {}))
    with pytest.raises(speech.SpeechFailed, match="403"):
        speech.speak("Hello")
    assert len(sent) == 1
    monkeypatch.delenv("SARVAM_API_KEY")
    with pytest.raises(speech.SpeechFailed, match="SARVAM_API_KEY is not set"):
        speech.speak("Hello")


def test_an_answer_without_sound_is_a_failure(sarvam):
    sarvam[1].append((200, {"audios": None}))
    with pytest.raises(speech.SpeechFailed):
        speech.speak("Hello")


# --- The browser call ---


class Line:
    """A customer in the browser."""

    def __init__(self, api, pg, db, models):
        self.api, self.pg, self.db, self.models = api, pg, db, models

    def start(self, visit_id, attempt=1):
        self.state = self.api.post("/browser-calls", json={"visit_id": visit_id, "attempt": attempt}).json()
        return self.state

    def reply(self, text, turn=None):
        turn = self.state["turn"] if turn is None else turn
        response = self.api.post(f"/browser-calls/{self.state['call_id']}/reply", json={"turn": turn, "text": text})
        assert response.status_code == 200, response.text
        self.state = response.json()
        return self.state

    def saved(self):
        return [r["reply"] for r in self.pg.execute(
            "SELECT reply FROM call_responses WHERE call_id = %s ORDER BY turn", (self.state["call_id"],))]

    def status(self, visit_id):
        return self.pg.execute("SELECT status FROM schedule WHERE visit_id = %s", (visit_id,)).fetchone()["status"]


@pytest.fixture(scope="module")
def place():
    mongo_name = f"voice_agent_check_{uuid.uuid4().hex[:6]}"
    models = {"hear": fakes.hear}
    kind = partial(CallGraph, extract=lambda question, reply: models["hear"](question, reply), answer=fakes.answer,
                   extract_new=lambda question, reply: models["hear_new"](question, reply))
    with seeded_schema() as schema, postgres.connect(schema, autocommit=True) as pg, mongo.client() as client:
        queue = CallQueue(pg, f"{schema}_calls")
        try:
            with TestClient(create_app(schema, mongo_name, queue.name, kind)) as api:
                yield api, pg, client[mongo_name], models
        finally:
            with postgres.connect("langgraph", autocommit=True) as saver:
                for row in pg.execute("SELECT DISTINCT call_id FROM call_responses").fetchall():
                    PostgresSaver(saver).delete_thread(row["call_id"])
            client.drop_database(mongo_name)
            for name in (queue.name, queue.parked):
                pg.execute("SELECT pgmq.drop_queue(%s)", (name,))


@pytest.fixture
def line(place):
    api, pg, db, models = place
    postgres.seed(pg, reset=True)
    models["hear"] = fakes.hear
    return Line(api, pg, db, models)


def test_a_whole_call_in_the_browser(line, monkeypatch):
    monkeypatch.setattr(speech, "transcribe", lambda audio, kind: "पानी लीक हो रहा है, शिव मंदिर के पास")
    monkeypatch.setattr(speech, "speak", lambda text, language: f"{language}: {text}".encode())
    said = line.start(1)
    assert said["turn"] == 0 and said["say"].startswith("नमस्ते Anita Sharma") and said["language"] == "hindi" and said["outcome"] is None
    sound = line.api.get(f"/browser-calls/{said['call_id']}/speech")
    assert sound.content.decode() == f"hindi: {said['say']}" and sound.headers["content-type"] == "audio/mpeg"
    assert "समझ नहीं आया" in line.reply("7")["say"]
    line.reply("1")
    heard = line.api.post("/transcribe", content=b"sound", headers={"Content-Type": "audio/webm;codecs=opus"}).json()
    assert line.reply(heard["text"])["outcome"] == "confirmed"
    assert line.status(1) == "confirmed" and len(line.saved()) == 3
    assert len(line.db.transcripts.find_one({"_id": said["call_id"]})["turns"]) == 4


def test_a_new_customer_is_saved_and_called_back(line):
    postgres.seed(line.pg, reset=True, demo=True)
    said = {"I am Rohan": {"name": "Rohan", "appliance": "washing machine"},
            "It leaks": {"problem": "leaking", "address": "14 MG Road", "landmark": "Shiv temple"},
            "4 to 6": {"preferred_slot": "4-6"}}
    line.models["hear_new"] = lambda question, reply: NewCustomerReply(**fakes.EMPTY | {"name": None, "address": None} | said[reply])
    enquiry = line.api.post("/enquiries").json()
    line.state = line.api.post("/browser-calls", json=enquiry).json()
    assert line.state["say"].startswith("Hello") and line.state["new_customer"] is None
    for reply in (*said, "1"):
        state = line.reply(reply)
    assert state["outcome"] == "booked" and state["new_customer"] == {
        "Name": "Rohan", "Language": "English", "Address": "14 MG Road", "Landmark": "Shiv temple",
        "Appliance": "washing machine", "Problem": "leaking", "Visit": "Tomorrow, 4 to 6 pm"}
    assert line.api.post("/browser-calls", json=enquiry).status_code == 404  # They are a customer now.
    assert state["visit_id"] in [visit["id"] for visit in line.api.get("/visits").json()]
    assert "Hello Rohan" in line.start(state["visit_id"])["say"] and line.reply("1")["outcome"] == "confirmed"


def test_a_call_is_about_one_thing(line):
    for body in ({}, {"visit_id": 1, "enquiry_id": 1}):
        assert line.api.post("/browser-calls", json=body).status_code == 422
    assert line.api.post("/browser-calls", json={"enquiry_id": 999}).status_code == 404


def test_a_reply_sent_twice_does_not_answer_the_next_question(line):
    line.start(1)
    first = line.reply("1")
    assert line.reply("1", turn=0) == first and line.saved() == ["1"]


def test_a_reply_after_the_end_changes_nothing(line):
    line.start(3)
    ended = line.reply("2")
    assert ended["outcome"] == "cancelled" and line.reply("1", turn=1) == ended and line.saved() == ["2"]


def test_a_turn_that_broke_down_is_finished_by_sending_it_again(line):
    def broken(question, reply):
        raise ConnectionError("network down")

    line.start(8)
    line.models["hear"] = broken
    with pytest.raises(ConnectionError):  # The test client passes on what a browser sees as a 500.
        line.reply("Do not call me again")
    line.models["hear"] = fakes.hear
    assert line.reply("Do not call me again")["outcome"] == "do_not_call"
    assert line.saved() == ["Do not call me again"]


def test_when_both_models_fail_the_customer_is_told(line):
    def down(question, reply):
        raise ModelsFailed("down")

    line.start(1)
    line.models["hear"] = down
    state = line.reply("Do not call me again")
    assert state["outcome"] == "failed" and state["say"] == messages.Hindi.FAILED


def test_danger_is_still_caught_while_the_models_are_down(line):
    def down(question, reply):
        raise ModelsFailed("down")

    line.start(6)
    line.models["hear"] = down
    assert line.reply("Geyser से जलने की smell आ रही है।")["outcome"] == "urgent"


def test_hanging_up_twice_passes_the_visit_to_a_person(line):
    line.start(2)
    assert line.reply(None)["outcome"] == "no_answer" and line.status(2) == "booked"
    line.start(2, attempt=2)
    assert line.reply(None)["outcome"] == "no_answer" and line.status(2) == "unconfirmed"


def test_two_requests_at_once_for_one_call(line):
    state = line.start(1)
    assert CallQueue(line.pg).lock(state["call_id"])
    try:
        busy = line.api.post(f"/browser-calls/{state['call_id']}/reply", json={"turn": 0, "text": "1"})
        assert busy.status_code == 409 and line.saved() == []
    finally:
        CallQueue(line.pg).unlock(state["call_id"])


def test_requests_that_make_no_sense(line, monkeypatch):
    api = line.api
    assert api.post("/browser-calls", json={"visit_id": 999}).status_code == 404
    assert api.post("/browser-calls/nobody/reply", json={"turn": 0, "text": "1"}).status_code == 404
    assert api.get("/browser-calls/nobody/speech").status_code == 404
    assert api.post("/transcribe", content=b"x", headers={"Content-Type": "text/plain"}).status_code == 415
    assert api.post("/transcribe", content=b"", headers={"Content-Type": "audio/webm"}).status_code == 422
    assert api.post("/transcribe", content=b"x" * 5_000_001, headers={"Content-Type": "audio/webm"}).status_code == 413

    def down(*args):
        raise speech.SpeechFailed("Sarvam answered 503.")

    monkeypatch.setattr(speech, "transcribe", down)
    failed = api.post("/transcribe", content=b"x", headers={"Content-Type": "audio/webm"})
    assert failed.status_code == 502 and failed.json()["detail"] == "Sarvam answered 503."


# --- The speech test ---


def test_recording_a_clip_replaces_the_earlier_take(line, monkeypatch, tmp_path):
    monkeypatch.setattr(clips, "FOLDER", tmp_path / "recordings")
    for kind in ("audio/mp4", "audio/webm;codecs=opus"):
        assert line.api.put("/clips/04", content=b"x", headers={"Content-Type": kind}).status_code == 204
    assert [path.name for path in clips.FOLDER.iterdir()] == ["04.webm"]
    assert [c["id"] for c in line.api.get("/clips").json() if c["recorded"]] == ["04"]
    assert line.api.put("/clips/99", content=b"x", headers={"Content-Type": "audio/webm"}).status_code == 404


@pytest.mark.parametrize("heard, errors", [
    ("हाँ कल आ जाइए", 0), ("हाँ, कल आइए।", 2), ("", 4), ("हाँ हाँ कल आ जाइए", 1),
])
def test_word_errors(heard, errors):
    assert clips.word_errors("हाँ, कल आ जाइए।", heard) == errors


def test_both_pages_are_served(line):
    for path in ("/", "/record", "/pages/voice.js", "/pages/style.css"):
        assert line.api.get(path).status_code == 200


@pytest.mark.parametrize("said, key", [("One.", "1"), ("एक", "1"), ("दो।", "2"), ("3.", "3"), ("7", "7"),
                                       ("one moment", None), ("दो बजे", None)])
def test_a_spoken_number_is_a_key(said, key):
    assert spoken_key(said) == key


def test_a_number_is_a_key_only_at_the_menu(line):
    line.start(3)
    assert messages.Hindi.confirm_time("2-4") in line.reply("One.")["say"] and line.saved() == ["1"]
    line.models["hear"] = lambda question, reply: fakes.CustomerReply(**fakes.EMPTY)
    line.reply("Two.")
    assert line.status(3) != "cancelled" and line.saved() == ["1", "Two."]
