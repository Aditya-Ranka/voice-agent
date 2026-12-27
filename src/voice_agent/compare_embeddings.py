"""Compare embedding models on Hindi, Hinglish and English questions about our own FAQ.

Usage: uv run python -m voice_agent.compare_embeddings   (writes results/embedding_test.md)
"""

import json
import time

import numpy as np

from voice_agent.db.postgres import ROOT
from voice_agent.models import embed_entries, embed_question
from voice_agent.rag import load_entries

MODELS = ["ollama:embeddinggemma", "ollama:qwen3-embedding:0.6b", "ollama:bge-m3"]


def unit(vectors) -> np.ndarray:
    vectors = np.array(vectors)
    return vectors / np.linalg.norm(vectors, axis=-1, keepdims=True)


def main() -> None:
    questions = json.loads((ROOT / "data/embedding_questions.json").read_text())
    entries = load_entries()
    titles = [e["title"] for e in entries]
    rows, notes = [], []
    for model in MODELS:
        stored = unit(embed_entries([f"{e['title']}\n{e['body']}" for e in entries], model))
        embed_question("warm up", model)  # Loading the model would distort the timing.
        first = top3 = 0
        right_scores, seconds = [], []
        for question, expected in questions["answerable"]:
            start = time.perf_counter()
            scores = stored @ unit(embed_question(question, model))
            seconds.append(time.perf_counter() - start)
            order = [titles[i] for i in np.argsort(-scores)]
            rank = order.index(expected) + 1
            first += rank == 1
            top3 += rank <= 3
            right_scores.append(scores[titles.index(expected)])
            if rank > 1:
                notes.append(f"| {model} | {question} | {expected} | {rank} | {order[0]} |")
        other = [float((stored @ unit(embed_question(q, model))).max()) for q in questions["not_covered"]]
        n = len(questions["answerable"])
        rows.append(
            f"| {model} | {first}/{n} | {top3}/{n} | {min(right_scores):.2f} | {max(other):.2f} |"
            f" {1000 * np.median(seconds):.0f} ms |"
        )
    report = "\n".join([
        "# Embedding model test", "",
        f"{len(questions['answerable'])} questions the FAQ answers and {len(questions['not_covered'])} it does not,"
        " in Hindi, Hinglish and English. The questions were written before the first run.",
        "This is a small test on our own questions: it can rule a model out, but not separate close scores.", "",
        "| Model | Right entry first | Right entry in top 3 | Lowest score, right entry | Highest score, question not covered | Median time |",
        "|---|---|---|---|---|---|", *rows, "",
        "## Right entry not first", "",
        "| Model | Question | Right entry | Its rank | Ranked first |", "|---|---|---|---|---|", *notes, "",
    ])
    (ROOT / "results/embedding_test.md").write_text(report)
    print(report)


if __name__ == "__main__":
    main()
