"""All settings, read once from the environment or .env."""

import os

from dotenv import load_dotenv

load_dotenv()  # Values already set in the shell win over .env.

# One model per job, as "provider:model", so switching needs no code change.
MODELS = {
    "call": os.getenv("CALL_MODEL", "groq:openai/gpt-oss-20b"),
    "judge": os.getenv("JUDGE_MODEL", "groq:openai/gpt-oss-120b"),
}

# If one model fails, the other takes over.
BACKUP_FOR = {"call": "judge", "judge": "call"}


# Turns FAQ entries and questions into vectors. After changing it, run "cli faq" again.
EMBED_MODEL = os.getenv("EMBED_MODEL", "ollama:qwen3-embedding:0.6b")

# The agent's voice, by Sarvam. Other voices: https://docs.sarvam.ai (Bulbul, voices)
VOICE_MODEL = os.getenv("VOICE_MODEL", "bulbul:v4-flash")
VOICE = os.getenv("VOICE", "simran_enhi_customer")  # Made for Hindi and English mixed.


def require(name: str) -> str:
    """Return a setting, or stop with a clear message if it is missing."""
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} is not set. Add it to .env (see .env.example).")
    return value
