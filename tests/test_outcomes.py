"""The same calls under every profile, compared with what happened before the agent adapted."""

import json

import outcomes
import pytest
from test_profiles import ANGRY, BUSY, COMBINATIONS

from voice_agent import call_graph
from voice_agent.schemas import FLAGS

BASELINE = json.loads(outcomes.BASELINE.read_text())


def differences(now, confused):
    """What happened differently from before the agent adapted.

    A confused customer is asked separately for each detail, so may give one that the agent used to
    stop asking for. Nothing else may differ, and a detail given before may not change or go missing.
    """
    now, found = json.loads(json.dumps(now, default=str)), []
    for name, result in now.items():
        before = json.loads(json.dumps(BASELINE[name]))
        if confused and name != "schedule":
            for detail in ("problem", "landmark"):
                if before["visit"][detail] is None:
                    before["visit"][detail] = result["visit"][detail]
        if result != before:
            found.append((name, before, result))
    return found


@pytest.mark.parametrize("language", ["english", "hindi"])
@pytest.mark.parametrize("profile", COMBINATIONS, ids=lambda p: "+".join(f for f in FLAGS if p[f]) or "normal")
def test_the_visits_end_the_same_for_every_profile(db, profile, language, monkeypatch):
    """The profile is on from the first line. The further calls and the 8 cases with their schedule."""
    real = call_graph.CallGraph.check_do_not_call

    def check_do_not_call(self, state):
        return real(self, state) | {"profile": profile}

    monkeypatch.setattr(call_graph.CallGraph, "check_do_not_call", check_do_not_call)
    now = outcomes.every_outcome(db, language=language)
    assert now.keys() == BASELINE.keys()
    assert differences(now, profile["confused"]) == []


@pytest.mark.parametrize("language", ["english", "hindi"])
def test_the_8_cases_end_the_same_even_if_every_reply_is_labelled_with_every_flag(db, language):
    now = outcomes.every_outcome(db, language=language, words=dict.fromkeys(FLAGS, "yes"), only="cases")
    assert differences(now, confused=True) == []


@pytest.mark.parametrize("words", [BUSY, ANGRY, BUSY | ANGRY])
def test_busy_and_frustrated_replies_change_no_result(db, words):
    assert differences(outcomes.every_outcome(db, words=words, only="calls"), confused=False) == []
