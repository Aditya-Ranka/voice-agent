"""The agent's own lines. Fixed text, so it can never invent a promise or a price.

Answers to questions are read out from data/faq.md and data/prices.md; see rag.py.
"""

SPOKEN = {"9-11": "9 to 11 am", "11-1": "11 am to 1 pm", "2-4": "2 to 4 pm", "4-6": "4 to 6 pm"}

MENU = "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."
NOT_HOME_MENU = "Then I will not confirm that visit. Press 2 to cancel it, or 3 to choose another time."
NOT_UNDERSTOOD = "Sorry, I did not get that."
CANCELLED = "Your visit is cancelled. Thank you for telling us. Goodbye."
DANGER = (
    "Please stop using the appliance. If it is safe to reach, switch it off and unplug it, and keep away from it."
    " I am alerting our team right now. If there is fire, smoke or a gas smell, leave the area and call 112."
)
DO_NOT_CALL = "I am sorry for the trouble. We will not call you again. Goodbye."
REST_NOT_KNOWN = "I do not know more than that, so I am passing your question to a colleague."
NO_ANSWER_KNOWN = "I do not have that information, so I am passing your question to a colleague."
TO_HUMAN = "A colleague will look into this. Your current booking is not confirmed until then. Goodbye."
FAILED = "Sorry, I am having a technical problem, so a colleague will take over from here. Goodbye."


def greeting(name: str, appliance: str, slot: str) -> str:
    return f"Hello {name}, this is the repair service about your {appliance} visit tomorrow, {SPOKEN[slot]}. {MENU}"


def confirm_time(slot: str) -> str:
    return f"Thank you. Your visit is tomorrow, {SPOKEN[slot]}. Tell me if another time would suit you better."


def ask_time(open_slots: list[str], keep: str | None, after: str = "") -> str:
    """Offer only what is really open, plus the customer's own slot if they may keep it."""
    offers = [SPOKEN[slot] for slot in open_slots]
    if offers:
        text = f"Tomorrow{after} I can offer {' or '.join(offers)}."
    else:
        text = f"There is nothing {'else ' if keep else ''}open tomorrow{after}."
    choices = "Which other day would suit you" if not offers else "Which would you like, or which other day"
    return f"{text} {choices}" + (f", or shall I keep {SPOKEN[keep]}?" if keep else "?")


def slot_full(slot: str) -> str:
    return f"Sorry, {SPOKEN[slot]} is full tomorrow. I have noted that you wanted it, but I cannot promise it."


def ask_details(missing: list[str]) -> str:
    questions = {
        "problem": "what is wrong with the appliance",
        "landmark": "what is a landmark near your home",
    }
    return f"Please tell me: {', and '.join(questions[m] for m in missing)}?"


def confirmed(slot: str) -> str:
    return f"Your visit is confirmed for tomorrow, {SPOKEN[slot]}. Thank you. Goodbye."


def another_day(day: str) -> str:
    return f"I have released tomorrow's visit. Our office will contact you to fix a time for: {day}. Goodbye."
