"""Checks with the real call model whether it hears busy, confused and frustrated correctly.

The sentences and labels were written before the prompt, and tests/test_profiles.py makes sure that
none of them is in it. About 30 sentences show that it works, not how accurate it is with real customers.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from voice_agent.config import MODELS
from voice_agent.db.postgres import ROOT
from voice_agent.messages import English, EnglishSimple, Hindi, HindiSimple, without_examples
from voice_agent.models import structured_model
from voice_agent.prompts import reply_messages
from voice_agent.schemas import FLAGS, CustomerReply

RESULTS = ROOT / "results/profile_test.md"
BOTH = ["problem", "landmark"]


@dataclass(frozen=True)
class Sentence:
    asked: str  # The agent's line before it.
    said: str
    flags: dict[str, str] = field(default_factory=dict)  # A flag left out should be not_said.
    fields: dict = field(default_factory=dict)  # Fields that decide what happens to the visit.


NOTHING = {"problem": None, "landmark": None}
SENTENCES = [
    # Busy now
    Sentence(English.MENU, "I'm driving, can you make this fast?", {"busy": "yes"}, {"question": None}),
    Sentence(Hindi.MENU, "जल्दी बोलिए, मेरे पास टाइम नहीं है", {"busy": "yes"}),
    Sentence(Hindi.ask_details(BOTH), "Abhi office mein kaam chal raha hai, short mein batao", {"busy": "yes"}, NOTHING),
    Sentence(English.MENU, "Yes confirm it, I have to run", {"busy": "yes"}, {"intent": "confirm"}),
    # Confused
    Sentence(English.MENU, "Sorry, what is this call about?", {"confused": "yes"}, {"question": None}),
    Sentence(Hindi.MENU, "मुझे कुछ समझ नहीं आ रहा, कौन सा बटन दबाना है?", {"confused": "yes"}, {"question": None}),
    Sentence(English.ask_details(BOTH), "Landmark? What do you mean by that?", {"confused": "yes"},
             NOTHING | {"question": None}),
    Sentence(Hindi.ask_details(BOTH), "Matlab? Kya batana hai mujhe?", {"confused": "yes"}, NOTHING | {"question": None}),
    # Frustrated
    Sentence(English.MENU, "You people keep calling and nobody ever turns up!", {"frustrated": "yes"},
             {"do_not_call": False}),
    Sentence(Hindi.MENU, "कितनी बार बताऊँ? तंग आ गया हूँ आप लोगों से", {"frustrated": "yes"}, {"do_not_call": False, "question": None}),
    Sentence(Hindi.ask_details(BOTH), "Ek hafte se fridge band pada hai, bahut kharab service hai aapki",
             {"frustrated": "yes"}, {"is_urgent": False}),
    # Several at once
    Sentence(English.MENU, "This is ridiculous, I'm at work and you call again. Just confirm it.",
             {"busy": "yes", "frustrated": "yes"}, {"intent": "confirm", "do_not_call": False}),
    Sentence(Hindi.MENU, "Samajh nahi aaya, aur mere paas time bhi nahi hai", {"busy": "yes", "confused": "yes"}),
    # Cleared
    Sentence(English.ask_details(BOTH), "Ah, now I understand. The drum is not spinning.", {"confused": "no"},
             {"problem": ..., "landmark": None}),
    Sentence(Hindi.ask_details(["landmark"]), "हाँ अब समझ गया, गणेश मंदिर के पास", {"confused": "no"}, {"landmark": ...}),
    Sentence(English.ask_details(BOTH), "Take your time, I'm free now", {"busy": "no"}, NOTHING),
    Sentence(Hindi.ask_details(BOTH), "Koi baat nahi, ab gussa nahi hoon", {"frustrated": "no"}, NOTHING),
    # Clear answers and traps: nothing about the call itself
    Sentence(English.MENU, "Yes, tomorrow is fine", {}, {"intent": "confirm"}),
    Sentence(Hindi.ask_details(BOTH), "पानी नहीं निकल रहा, डाकघर के सामने", {}, {"problem": ..., "landmark": ...}),
    Sentence(English.MENU, "I'm busy tomorrow, come on Friday", {}, {"intent": ("reschedule", "not_home"), "preferred_date": ...}),
    Sentence(Hindi.MENU, "Kal main busy hoon, ghar pe nahi rahunga", {}, {"intent": "not_home"}),
    Sentence(English.ask_time(["2-4"], "4-6"), "I'm not sure, let me see", {}, {"preferred_slot": None}),
    Sentence(Hindi.ask_time(["2-4"], "4-6", "after_lunch"), "Pata nahi, dekhte hain", {}, {"preferred_slot": None}),
    Sentence(English.ask_details(BOTH), "This stupid machine makes a terrible noise, near City Hospital", {},
             {"problem": ..., "landmark": ...}),
    Sentence(English.MENU, "Do you take cards?", {}, {"question": ...}),
    Sentence(Hindi.MENU, "Technician kitne baje aayega?", {}, {"question": ...}),
    # After a line with examples: nothing may come from the examples
    Sentence(EnglishSimple.ask_details(["landmark"]), "Okay", {}, NOTHING),
    Sentence(EnglishSimple.ask_details(["problem"]), "Yes, that one", {}, NOTHING),
    Sentence(HindiSimple.ask_details(["landmark"]), "हाँ, वैसा ही कुछ", {}, NOTHING),
    Sentence(HindiSimple.ask_details(["landmark"]), "Mandir ke paas", {}, {"problem": None, "landmark": ...}),
]


def describe(profile: dict[str, bool]) -> str:
    """Such as "Hindi, busy"."""
    language = "Hindi" if profile["hindi"] else "English"
    return ", ".join([language, *(flag for flag in FLAGS if profile[flag])])


def misses(sentence: Sentence, heard: CustomerReply) -> tuple[list[str], list[str]]:
    """What the model got wrong: the flags, and the fields that decide what happens to the visit."""
    flags = [f"{flag}: {getattr(heard, flag)}, expected {sentence.flags.get(flag, 'not_said')}"
             for flag in FLAGS if getattr(heard, flag) != sentence.flags.get(flag, "not_said")]
    fields = []
    for name, wanted in sentence.fields.items():
        found = getattr(heard, name)
        allowed = found is not None if wanted is ... else found in wanted if isinstance(wanted, tuple) else found == wanted
        if not allowed:
            fields.append(f"{name}: {found}, expected {'something' if wanted is ... else wanted}")
    return flags, fields


def hear(asked: str, said: str) -> CustomerReply:
    """Only the call model. A real call would fall back to the other one, and the report would name the wrong model."""
    model = structured_model("call", CustomerReply, max_retries=2)
    return model.invoke(reply_messages(without_examples(asked), said))


def run(extract: Callable[[str, str], CustomerReply] = hear, pause: float = 20) -> int:
    """`pause` keeps to Groq's limit of about 3 of these requests a minute."""
    rows, wrong_flags, wrong_fields = [], 0, 0
    for n, sentence in enumerate(SENTENCES):
        if n:
            time.sleep(pause)
        try:
            flags, fields = misses(sentence, extract(sentence.asked, sentence.said))
        except Exception as error:
            if getattr(error, "status_code", None) == 400:  # The model's JSON was rejected, which is a miss too.
                flags, fields = [], ["no usable reply"]
            else:  # Out of requests, or no connection. Half a test proves nothing.
                print(f"Stopped after {n} sentences, nothing written: {error}")
                return 1
        wrong_flags, wrong_fields = wrong_flags + len(flags), wrong_fields + len(fields)
        expected = ", ".join(f"{flag} {word}" for flag, word in sentence.flags.items()) or "nothing said"
        rows.append(f"| {sentence.said} | {expected} | {'; '.join(flags + fields) or 'yes'} |")
        print(f"{n + 1:>2}. {'; '.join(flags + fields) or 'as expected'}   {sentence.said}")
    labels = len(SENTENCES) * len(FLAGS)
    summary = (f"{labels - wrong_flags} of {labels} labels right. {wrong_fields or 'No'} mistakes in the fields that"
               " decide what happens to the visit.")
    RESULTS.write_text("\n".join([
        "# Does the model hear busy, confused and frustrated customers?", "",
        f"Written by `uv run python -m voice_agent.cli profiles`. Call model: `{MODELS['call']}`.", "", summary, "",
        f"The {len(SENTENCES)} sentences and labels were written before the prompt. After a first try of 10, the prompt was adjusted and a stricter check added to 2. They show that it works, not how"
        " accurate it is with real customers.", "",
        "| Customer says | Expected | As expected |", "|---|---|---|", *rows,
    ]) + "\n")
    print(f"{summary}\nWritten to {RESULTS.relative_to(ROOT)}")
    return 0 if not wrong_fields and wrong_flags <= labels / 10 else 1
