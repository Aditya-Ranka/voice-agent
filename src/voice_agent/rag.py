"""Answers questions from the FAQ and price list, or admits that it cannot.

    question -> embed -> closest entries in pgvector -> model chooses which ones answer it

The agent reads the chosen entries out word for word. When the model wrote the answers
itself, it dropped the conditions of the warranty and invented a promise of a quote.
Each entry has the same text in Hindi. Questions are matched with the English one only, which is what
results/embedding_test.md measured, and the Hindi one is read out if the call is in Hindi.
"""

import re
from dataclasses import dataclass, field

from voice_agent.config import EMBED_MODEL
from voice_agent.db.postgres import ROOT
from voice_agent.models import ask, embed_entries, embed_question
from voice_agent.prompts import choice_messages
from voice_agent.schemas import FaqChoice

SOURCES = ("faq.md", "prices.md")
ENTRIES_USED = 5
MOST_READ_OUT = 2
# Only drops obvious mismatches. In results/embedding_test.md, right entries scored as low as
# 0.38 and uncovered questions as high as 0.49, so the model has to make the real decision.
MIN_SIMILARITY = 0.3


@dataclass
class Answer:
    text: str | None  # None when nothing useful was found.
    complete: bool  # False means a person must still answer.
    entries: list[str] = field(default_factory=list)  # Titles used, for the decision log.


def load_entries() -> list[dict]:
    """Split the files at their headings: one heading and its text is one entry."""
    entries = []
    for source in SOURCES:
        for section in re.split(r"^## ", (ROOT / "data" / source).read_text(), flags=re.M)[1:]:
            title, text = section.split("\n", 1)
            body, hindi = text.split("\nHindi:")  # An entry without its Hindi text is an error here.
            entries.append(
                {"title": title.strip(), "body": body.strip(), "body_hindi": hindi.strip(), "source": source}
            )
    return entries


def index(conn) -> int:
    """Embed every entry and replace what is stored. Returns how many there are."""
    entries = load_entries()
    vectors = embed_entries([f"{e['title']}\n{e['body']}" for e in entries])
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("DELETE FROM faq_chunks")
        cur.executemany(
            "INSERT INTO faq_chunks (title, body, body_hindi, source, embed_model, embedding)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            [(e["title"], e["body"], e["body_hindi"], e["source"], EMBED_MODEL, str(v))
             for e, v in zip(entries, vectors, strict=True)],
        )
    return len(entries)


def search(conn, question: str) -> list[dict]:
    """The closest entries, best first. <=> is cosine distance, so 1 minus it is similarity."""
    rows = conn.execute(
        "SELECT title, body, body_hindi, 1 - (embedding <=> %(q)s::vector) AS similarity FROM faq_chunks"
        " WHERE embed_model = %(model)s ORDER BY embedding <=> %(q)s::vector LIMIT %(n)s",
        {"q": str(embed_question(question)), "model": EMBED_MODEL, "n": ENTRIES_USED},
    ).fetchall()
    if not rows:
        raise RuntimeError('The FAQ is not indexed for this embedding model. Run "cli faq".')
    return [row for row in rows if row["similarity"] >= MIN_SIMILARITY]


def answer(conn, question: str, language: str = "english") -> Answer:
    found = search(conn, question)
    if not found:
        return Answer(None, complete=False)
    choice = ask("call", FaqChoice, choice_messages(question, [f"{row['title']}: {row['body']}" for row in found]))
    # dict.fromkeys drops repeats but keeps the order. Numbers that do not exist are ignored.
    chosen = [found[n - 1] for n in dict.fromkeys(choice.entries) if 1 <= n <= len(found)][:MOST_READ_OUT]
    if not chosen:
        return Answer(None, complete=False)
    body = "body_hindi" if language == "hindi" else "body"
    return Answer(" ".join(row[body] for row in chosen), choice.complete, [row["title"] for row in chosen])
