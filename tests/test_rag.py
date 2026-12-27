"""The FAQ search on real pgvector, with fake embeddings and a fake model."""

import pytest

from voice_agent import rag
from voice_agent.schemas import FaqChoice

WORDS = ["fee", "pay", "warranty", "geyser"]


def fake_vector(text):
    """One number per known word, so texts that share words are close."""
    return [float(text.lower().count(word)) for word in WORDS] + [0.1]


@pytest.fixture
def faq(db, monkeypatch):
    monkeypatch.setattr(rag, "embed_entries", lambda texts: [fake_vector(t) for t in texts])
    monkeypatch.setattr(rag, "embed_question", fake_vector)
    monkeypatch.setattr(rag, "MIN_SIMILARITY", 0.5)
    rag.index(db)
    return db


@pytest.fixture
def model_picks(monkeypatch):
    """Make the model choose entries by number. Returns what it was shown."""
    def setup(*entries, complete=True):
        seen = []
        monkeypatch.setattr(
            rag, "ask", lambda job, schema, messages: seen.append(messages) or FaqChoice(entries=entries, complete=complete)
        )
        return seen
    return setup


def test_every_heading_becomes_an_entry():
    entries = rag.load_entries()
    assert {e["source"] for e in entries} == set(rag.SOURCES)
    assert all(e["title"] and e["body"] for e in entries)
    assert "Visit fee" in [e["title"] for e in entries]


def test_search_finds_the_closest_entry_first(faq):
    assert rag.search(faq, "geyser")[0]["title"] == "Geyser descaling"


def test_indexing_again_replaces_the_entries(faq):
    before = rag.index(faq)
    assert faq.execute("SELECT count(*) AS n FROM faq_chunks").fetchone()["n"] == before


def test_the_chosen_entry_is_read_out_word_for_word(faq, model_picks):
    seen = model_picks(1, complete=False)
    found = rag.answer(faq, "What is the fee?")
    stored = next(e["body"] for e in rag.load_entries() if e["title"] == "Visit fee")
    assert "1. Visit fee: The visit fee is Rs 299." in seen[0][1][1]
    assert (found.text, found.complete, found.entries) == (stored, False, ["Visit fee"])


def test_a_hindi_call_gets_the_hindi_text_of_the_same_entry(faq, model_picks):
    seen = model_picks(1)
    found = rag.answer(faq, "What is the fee?", "hindi")
    entry = next(e for e in rag.load_entries() if e["title"] == "Visit fee")
    assert (found.text, found.entries) == (entry["body_hindi"], ["Visit fee"])
    assert "Hindi" not in seen[0][1][1] and entry["body_hindi"] not in seen[0][1][1]


def test_choosing_nothing_means_not_known(faq, model_picks):
    model_picks(complete=True)  # Even if the model wrongly calls that complete.
    found = rag.answer(faq, "What is the fee?")
    assert found.text is None and not found.complete


def test_numbers_that_do_not_exist_are_ignored(faq, model_picks):
    model_picks(0, 99, -1)
    assert rag.answer(faq, "What is the fee?").text is None


def test_an_unrelated_question_never_reaches_the_model(faq, model_picks, monkeypatch):
    monkeypatch.setattr(rag, "MIN_SIMILARITY", 1.1)
    seen = model_picks(1)
    assert rag.answer(faq, "Do you sell cars?").text is None
    assert seen == []


def test_searching_before_indexing_is_an_error_not_an_empty_answer(db, monkeypatch):
    monkeypatch.setattr(rag, "embed_question", fake_vector)
    with pytest.raises(RuntimeError, match="not indexed"):
        rag.search(db, "fee")
