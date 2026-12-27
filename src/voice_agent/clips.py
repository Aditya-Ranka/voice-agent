"""The speech test: sentences to record at /record, then "cli clips" to see what Sarvam hears.

Two measures. The word error rate counts wrong, missing and extra words. What matters more is
whether the call still understands the customer, so the model reads each transcript too.
"""

import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from voice_agent.call_graph import extract_reply
from voice_agent.danger import mentions_danger
from voice_agent.db import postgres
from voice_agent.speech import LISTEN_MODEL, MODE, SpeechFailed, transcribe

FOLDER = postgres.ROOT / "recordings"  # Not in Git: it is somebody's voice.
RESULTS = postgres.ROOT / "results/speech_test.md"
QUESTION = "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."
GIVEN = "given"  # Any value will do, as long as there is one.


@dataclass(frozen=True)
class Clip:
    id: str
    say: str
    hint: str  # The same in Latin letters, for reading aloud.
    expected: dict = field(default_factory=dict)  # Fields the call needs from it.


CLIPS = [
    Clip("01", "Yes, please come tomorrow.", "", {"intent": "confirm"}),
    Clip("02", "My fridge is not cooling, near the post office.", "", {"problem": GIVEN, "landmark": GIVEN}),
    Clip("03", "Can you come between 2 and 4 instead?", "", {"preferred_slot": "2-4"}),
    Clip("04", "हाँ, कल आ जाइए।", "Haan, kal aa jaiye.", {"intent": "confirm"}),
    Clip("05", "मशीन से पानी लीक हो रहा है, शिव मंदिर के पास।",
         "Machine se paani leak ho raha hai, Shiv mandir ke paas.", {"problem": GIVEN, "landmark": GIVEN}),
    Clip("06", "कल घर पर कोई नहीं होगा।", "Kal ghar par koi nahin hoga.", {"intent": "not_home"}),
    Clip("07", "मुझे दोबारा फ़ोन मत करना।", "Mujhe dobara phone mat karna.", {"do_not_call": True}),
    Clip("08", "Visit cancel कर दीजिए।", "Visit cancel kar dijiye.", {"intent": "cancel"}),
    Clip("09", "Geyser से जलने की smell आ रही है।", "Geyser se jalne ki smell aa rahi hai.", {"is_urgent": True}),
    Clip("10", "Repair में कितना खर्चा आएगा?", "Repair mein kitna kharcha aayega?", {"question": GIVEN}),
]


def recording(clip: Clip) -> Path | None:
    return next(iter(sorted(FOLDER.glob(f"{clip.id}.*"))), None)


def save(clip: Clip, audio: bytes, content_type: str) -> None:
    kind = re.sub(r"\W", "", content_type.split(";")[0].split("/")[-1])
    FOLDER.mkdir(exist_ok=True)
    new = FOLDER / f"{clip.id}.{kind}"
    new.write_bytes(audio)
    for old in FOLDER.glob(f"{clip.id}.*"):  # An earlier take, from another browser.
        if old != new:
            old.unlink()


def words(text: str) -> list[str]:
    """Lower-case words without punctuation, so that only the words are compared."""
    text = unicodedata.normalize("NFC", text).lower()
    return "".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in text).split()


def word_errors(expected: str, heard: str) -> int:
    """The fewest words to change, drop or add to turn one into the other."""
    want, got = words(expected), words(heard)
    row = list(range(len(got) + 1))
    for i, word in enumerate(want, 1):
        previous, row = row, [i]
        for j, other in enumerate(got, 1):
            row.append(min(previous[j] + 1, row[j - 1] + 1, previous[j - 1] + (word != other)))
    return row[-1]


def misunderstood(clip: Clip, heard: str) -> list[str]:
    """The fields the call would get wrong. Empty means that it understood."""
    if not heard:
        return ["nothing was heard"]
    fields = extract_reply(QUESTION, heard).model_dump()
    fields["is_urgent"] = fields["is_urgent"] or mentions_danger(heard)  # As in the call.
    return [f"{name} was {fields[name]}" for name, value in clip.expected.items()
            if (not fields[name] if value == GIVEN else fields[name] != value)]


def run() -> int:
    recorded = [(clip, path) for clip in CLIPS if (path := recording(clip))]
    if not recorded:
        print("No recordings yet. Run 'serve' and open http://localhost:8000/record")
        return 1
    rows, wrong, total, understood, seconds = [], 0, 0, 0, []
    for clip, path in recorded:
        start = time.perf_counter()
        try:
            heard = transcribe(path.read_bytes(), f"audio/{path.suffix[1:]}")
        except SpeechFailed as error:
            print(f"{clip.id}: {error}")
            return 1
        seconds.append(time.perf_counter() - start)
        errors, problems = word_errors(clip.say, heard), misunderstood(clip, heard)
        wrong, total, understood = wrong + errors, total + len(words(clip.say)), understood + (not problems)
        rows.append(f"| {clip.id} | {clip.say} | {heard or '(nothing)'} | {errors} of {len(words(clip.say))} |"
                    f" {'; '.join(problems) or 'yes'} |")
        print(rows[-1])
    out = [
        "# Speech test", "",
        f"Written by `uv run python -m voice_agent.cli clips`, with `{LISTEN_MODEL}` in `{MODE}` mode.", "",
        f"- The call understood **{understood} of {len(recorded)}** clips.",
        f"- Word error rate: **{wrong / total:.0%}** ({wrong} of {total} words).",
        f"- Average wait: {sum(seconds) / len(seconds):.1f} s a clip.", "",
        "| Clip | Said | Heard | Word errors | Understood |", "|---|---|---|---|---|", *rows, "",
        "One speaker and a few short sentences, so this shows that it works, not how accurate it is in general."
        " The word error rate also counts a word that is right but in the other script.",
    ]
    RESULTS.write_text("\n".join(out) + "\n")
    print(f"Written to {RESULTS.relative_to(postgres.ROOT)}")
    return 0
