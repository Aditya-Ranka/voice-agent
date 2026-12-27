"""What happens when a model fails, using fake models."""

import pytest

from voice_agent import models


class RateLimited(Exception):
    status_code = 429

    def __init__(self, wait):
        self.response = type("Response", (), {"headers": {"retry-after": str(wait)}})()


@pytest.fixture
def script(monkeypatch):
    """Give each model a list of results. Returns the models called and the waits, in order."""
    def setup(**results):
        calls, waits = [], []

        class Fake:
            def __init__(self, job):
                self.job = job

            def invoke(self, messages):
                calls.append(self.job)
                result = results[self.job].pop(0)
                if isinstance(result, Exception):
                    raise result
                return result

        monkeypatch.setattr(models, "structured_model", lambda job, schema: Fake(job))
        monkeypatch.setattr(models.time, "sleep", waits.append)
        return calls, waits
    return setup


def test_retries_once_then_uses_the_other_model(script):
    calls, _ = script(call=[ValueError("bad JSON"), ValueError("bad JSON")], judge=["ok"])
    assert models.ask("call", None, []) == "ok"
    assert calls == ["call", "call", "judge"]


def test_gives_up_when_both_models_fail(script):
    calls, _ = script(call=[ValueError()] * 2, judge=[ValueError()] * 2)
    with pytest.raises(models.ModelsFailed):
        models.ask("call", None, [])
    assert calls == ["call", "call", "judge", "judge"]


def test_a_rate_limit_is_waited_for_and_not_counted_as_a_failure(script):
    calls, waits = script(call=[RateLimited(3), RateLimited(4), ValueError("bad JSON"), "ok"], judge=[])
    assert models.ask("call", None, []) == "ok"
    assert calls == ["call"] * 4
    assert waits == [3, 4]


def test_a_long_rate_limit_switches_model_instead_of_leaving_silence(script):
    calls, waits = script(call=[RateLimited(600)], judge=["ok"])
    assert models.ask("call", None, []) == "ok"
    assert calls == ["call", "judge"]
    assert waits == []
