"""Both languages must say the same things, because the call graph does not know which one it uses."""

import re

import pytest

from voice_agent.messages import VERSIONS, English, Hindi, lines
from voice_agent.rag import load_entries

SLOTS = ["9-11", "11-1", "2-4", "4-6"]
CALLS = [
    ("greeting", ("Anita Sharma", "geyser", "9-11")), ("confirm_time", ("11-1",)), ("slot_full", ("2-4",)),
    ("confirmed", ("4-6",)), ("another_day", ("Sunday", "2-4")), ("another_day", ("Sunday", None)),
    ("ask_details", (["problem", "landmark"],)), ("ask_details", (["landmark"],)),
    ("thanks", ("Rohan",)), ("ask_new", (["customer", "appliance"], None)), ("ask_new", (["problem", "address"], "geyser")),
    ("offer", (["4-6"],)), ("offer", (SLOTS,)), ("nothing_free", ("geyser",)), ("when", ("4-6", None)),
    ("when", ("2-4", "Sunday")), ("read_back", (["Rohan", "geyser"],)), ("near", ("City Mall",)), ("booked", ("4-6",)),
    ("office_will_call", (None,)), ("office_will_call", ("Sunday",)),
    *[("ask_time", (free, keep, part)) for free in ([], ["9-11"], SLOTS) for keep in (None, "2-4")
      for part in (None, "before_lunch", "after_lunch")],
]


def numbers(text):
    return sorted(re.findall(r"\d+(?:,\d+)*", text))


def names(language):
    return {name for name in vars(language) if not name.startswith("_")}


def test_both_languages_have_every_line():
    assert names(English) == names(Hindi)
    assert English.SPOKEN.keys() == Hindi.SPOKEN.keys() == set(SLOTS) and English.PART.keys() == Hindi.PART.keys()


@pytest.mark.parametrize("name", [n for n in sorted(names(English)) if isinstance(getattr(English, n), str)])
def test_fixed_lines_have_the_same_numbers(name):
    assert numbers(getattr(English, name)) == numbers(getattr(Hindi, name))


@pytest.mark.parametrize("name, values", CALLS)
def test_lines_with_values_have_the_same_numbers(name, values):
    english, hindi = getattr(English, name)(*values), getattr(Hindi, name)(*values)
    assert numbers(english) == numbers(hindi) and english != hindi
    assert english.count("?") == hindi.count("?") and "None" not in hindi


def test_every_faq_entry_has_hindi_text_with_the_same_numbers():
    for entry in load_entries():
        assert re.search(r"[\u0900-\u097F]", entry["body_hindi"]), entry["title"]
        assert numbers(entry["body"]) == numbers(entry["body_hindi"]), entry["title"]


# --- The short and simple versions ---

VERSION_PAIRS = [(language, version) for language in VERSIONS for version in ("short", "simple")]
SAFE = ["DANGER", "DO_NOT_CALL", "TO_HUMAN", "FAILED", "CANCELLED", "NO_ANSWER_KNOWN", "REST_NOT_KNOWN",
        "slot_full", "another_day", "greeting"]


@pytest.mark.parametrize("language, version", VERSION_PAIRS)
def test_lines_that_protect_people_never_change(language, version):
    assert not set(SAFE) & names(lines(language, version))


def test_both_languages_have_the_same_special_versions():
    for version in ("short", "simple"):
        assert names(lines("english", version)) == names(lines("hindi", version))


@pytest.mark.parametrize("language, version", VERSION_PAIRS)
def test_every_version_has_the_same_keys_and_times(language, version):
    special, normal = lines(language, version), lines(language)
    for name in ("MENU", "NOT_HOME_MENU"):
        assert numbers(getattr(special, name)) == numbers(getattr(normal, name))
    for name, values in CALLS:
        text = getattr(special, name)(*values)
        assert numbers(text) == numbers(getattr(normal, name)(*values)) and "None" not in text
        if name == "ask_time":
            assert text.count("?") == 1
