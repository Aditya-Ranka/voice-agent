"""The training samples must match the prompt and JSON format that the agent really uses."""

import json

from voice_agent.cases import CASES
from voice_agent.db.postgres import ROOT
from voice_agent.prompts import EXTRACT_REPLY
from voice_agent.schemas import FLAGS, CustomerReply

SAMPLES = [json.loads(line) for line in (ROOT / "data/finetune_samples.jsonl").read_text().splitlines()]


def test_ten_samples_follow_the_real_prompt_and_schema():
    assert len(SAMPLES) == 10
    for sample in SAMPLES:
        system, user, assistant = sample["messages"]
        assert [m["role"] for m in sample["messages"]] == ["system", "user", "assistant"]
        assert system["content"] == EXTRACT_REPLY and "\nCustomer replied: " in user["content"]
        reply = json.loads(assistant["content"])
        assert CustomerReply(**reply).model_dump() == reply  # Every field is there, and nothing else.


def test_every_intent_and_language_appears():
    replies = [CustomerReply(**json.loads(sample["messages"][2]["content"])) for sample in SAMPLES]
    assert {r.intent for r in replies} == {"confirm", "cancel", "reschedule", "not_home", "question", "other"}
    assert {r.language for r in replies} == {"hindi", "english", "hinglish"}


def test_every_flag_appears():
    replies = [json.loads(sample["messages"][2]["content"]) for sample in SAMPLES]
    assert all({"yes", "not_said"} <= {reply[flag] for reply in replies} for flag in FLAGS)


def test_no_test_case_is_used_for_training():
    said = {reply for case in CASES for reply in case.replies}
    assert not said & {s["messages"][1]["content"].split("\nCustomer replied: ")[1] for s in SAMPLES}
