"""Speech to text and back, both by Sarvam. The only file that knows which speech provider is used."""

import base64
import time
from functools import lru_cache

import httpx

from voice_agent.config import VOICE, VOICE_MODEL, require

URL = "https://api.sarvam.ai"
LISTEN_MODEL = "saaras:v4"
MODE = "codemix"  # Hindi words in Hindi script, English words in English: how our prompts expect them.
LANGUAGE_CODES = {"english": "en-IN", "hindi": "hi-IN"}  # Decides how numbers are read out.
TRY_AGAIN = {429, 500, 502, 503, 504}


class SpeechFailed(Exception):
    """Sarvam gave no usable answer. The call can go on in text."""


def transcribe(audio: bytes, content_type: str) -> str:
    """What was said, in Hindi, English or a mix. Empty if nothing was. At most 30 seconds of audio."""
    kind = content_type.split(";")[0].strip()  # Browsers send "audio/webm;codecs=opus".
    reply = _post("/speech-to-text", data={"model": LISTEN_MODEL, "mode": MODE},
                  files={"file": (f"reply.{kind.split('/')[-1]}", audio, kind)})
    return (reply.get("transcript") or "").strip()


@lru_cache(maxsize=200)  # The agent repeats many lines, and each one costs credits.
def speak(text: str, language: str = "english") -> bytes:
    """The line as MP3 audio."""
    reply = _post("/text-to-speech", json={
        "text": text, "language_code": LANGUAGE_CODES[language], "model": VOICE_MODEL, "speaker": VOICE,
        "output_audio_codec": "mp3",
    })
    try:
        return base64.b64decode("".join(reply["audios"]), validate=True)
    except (KeyError, TypeError, ValueError) as error:
        raise SpeechFailed("Sarvam sent no audio.") from error


def _post(path: str, **body) -> dict:
    """One retry, and only for problems that may pass."""
    try:
        headers = {"api-subscription-key": require("SARVAM_API_KEY")}
    except RuntimeError as error:
        raise SpeechFailed(str(error)) from error
    for last_try in (False, True):
        try:
            response = httpx.post(URL + path, headers=headers, timeout=20, **body)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as error:
            status, problem = error.response.status_code, f"Sarvam answered {error.response.status_code}."
            if last_try or status not in TRY_AGAIN:
                raise SpeechFailed(problem) from error
        except (httpx.TransportError, ValueError) as error:
            if last_try:
                raise SpeechFailed(f"Could not reach Sarvam: {type(error).__name__}.") from error
        time.sleep(1)
    raise AssertionError("unreachable")
