"""What the model would hear in the test cases' lines, so that workers can run without a model."""

from voice_agent.rag import Answer
from voice_agent.schemas import CustomerReply

EMPTY = {
    "intent": "other", "appliance": None, "problem": None, "landmark": None, "preferred_date": None,
    "preferred_slot": None, "part_of_day": None, "slot_is_vague": False, "is_urgent": False,
    "question": None, "do_not_call": False, "language": "english",
    "busy": "not_said", "confused": "not_said", "frustrated": "not_said",
}
HEARD = {  # The start of each line, and what it means.
    "पानी लीक": {"language": "hindi", "problem": "water leak", "landmark": "Shiv temple"},
    "Actually, I will not": {"intent": "not_home"},
    "Come sometime after": {"part_of_day": "after_lunch", "slot_is_vague": True},
    "Pata nahi": {"language": "hinglish"},
    "Can you come 11": {"intent": "reschedule", "preferred_slot": "11-1"},
    "Theek hai": {"language": "hinglish", "intent": "confirm", "preferred_slot": "9-11", "problem": "not cooling", "landmark": "City Mall"},
    "Geyser se": {"language": "hinglish", "problem": "burning smell", "is_urgent": True},
    "How much": {"intent": "question", "question": "How much will the repair cost?"},
    "AC is not": {"problem": "not cooling", "landmark": "post office"},
    "Do not call": {"do_not_call": True},
    "दोपहर 2": {"language": "hindi", "intent": "reschedule", "preferred_slot": "2-4", "problem": "does not spin", "landmark": "SBI"},
}


def hear(question: str, reply: str) -> CustomerReply:
    return CustomerReply(**EMPTY | next(heard for start, heard in HEARD.items() if reply.startswith(start)))


def answer(question: str, language: str) -> Answer:
    return Answer("Visit fee Rs 299 है।" if language == "hindi" else "The visit fee is Rs 299.", complete=False, entries=["Visit fee"])
