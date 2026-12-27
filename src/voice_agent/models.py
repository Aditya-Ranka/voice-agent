"""The only file that knows which model provider is in use."""

import time

from langchain.chat_models import init_chat_model
from langchain.embeddings import init_embeddings
from langchain_core.runnables import Runnable
from pydantic import BaseModel

from voice_agent.config import BACKUP_FOR, EMBED_MODEL, MODELS

# Some embedding models are trained to see a label before the text: (question, entry).
EMBED_LABELS = {
    "embeddinggemma": ("task: search result | query: ", "title: none | text: "),
    "qwen3-embedding": (
        "Instruct: Given a customer's question, find the FAQ or price list entry that answers it\nQuery: ", ""
    ),
}

LONGEST_WAIT = 30  # Seconds. Nobody stays on a call longer than this in silence.


class ModelsFailed(Exception):
    """Neither the chosen model nor its backup gave a usable answer."""


def structured_model(job: str, schema: type[BaseModel], max_retries: int = 0) -> Runnable:
    """Return the model for a job ("call" or "judge"), replying as `schema`.

    json_schema asks the provider to follow our schema. LangChain only makes this a
    guarantee on Groq's GPT-OSS models, so Pydantic still validates every reply.
    """
    # No retries by default: ask() below does that, so there is one place to look.
    model = init_chat_model(MODELS[job], temperature=0, timeout=30, max_retries=max_retries)
    options = {"strict": True} if MODELS[job].startswith("groq:") else {}
    return model.with_structured_output(schema, method="json_schema", **options)


def ask[T: BaseModel](job: str, schema: type[T], messages: list) -> T:
    """Ask a model: try, retry once, then the other model twice, then give up.

    A rate limit is not a failure, so waiting for one does not use up a try.
    """
    last_error: Exception | None = None
    for name in (job, BACKUP_FOR[job]):
        tries, waited = 0, 0.0
        while tries < 2:
            try:
                reply = structured_model(name, schema).invoke(messages)
                if reply is not None:
                    return reply
                last_error = ValueError("empty reply")
            except Exception as error:  # Any provider error or invalid JSON.
                last_error = error
                if getattr(error, "status_code", None) == 429:
                    seconds = _retry_after(error)
                    if waited + seconds > LONGEST_WAIT:
                        break  # Limits are per model, so the other one may be free now.
                    time.sleep(seconds)
                    waited += seconds
                    continue
            tries += 1
    raise ModelsFailed(f"{type(last_error).__name__}: {str(last_error)[:200]}") from last_error


def _retry_after(error: Exception) -> float:
    """The wait the provider asked for, or 5 seconds if it did not say."""
    try:
        return max(1.0, float(error.response.headers["retry-after"]))
    except (AttributeError, KeyError, ValueError):
        return 5.0


def embed_question(text: str, model: str = EMBED_MODEL) -> list[float]:
    return init_embeddings(model).embed_query(_labels(model)[0] + text)


def embed_entries(texts: list[str], model: str = EMBED_MODEL) -> list[list[float]]:
    return init_embeddings(model).embed_documents([_labels(model)[1] + text for text in texts])


def _labels(model: str) -> tuple[str, str]:
    return next((labels for name, labels in EMBED_LABELS.items() if name in model), ("", ""))
