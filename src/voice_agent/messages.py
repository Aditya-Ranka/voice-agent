"""The agent's own lines, in English and Hindi. Fixed text, so it can never invent a promise or a price.

English and Hindi have the same names in them, so the call graph says `lines("hindi").MENU` and does
not care which one it got. The Hindi keeps the English words people use on such calls, and avoids verbs
that would give the agent or the customer a gender.

Each language has a short version for a busy customer and a simple one for a confused customer. They hold
only the lines that differ. Every other line, such as the danger advice, is the same for everyone.

Answers to questions are read out from data/faq.md and data/prices.md; see rag.py.
"""


class English:
    SPOKEN = {"9-11": "9 to 11 am", "11-1": "11 am to 1 pm", "2-4": "2 to 4 pm", "4-6": "4 to 6 pm"}
    PART = {"before_lunch": " before lunch", "after_lunch": " after lunch", None: ""}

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

    # Said once, when the agent first notices.
    NOTICED = {
        "frustrated": "I understand, and I apologise for the trouble.",
        "confused": "No problem, let us go step by step.",
        "busy": "I will be quick.",
    }
    STILL_NOT_UNDERSTOOD = "I am sorry, I still did not get that."  # To a frustrated customer.
    SORRY_AGAIN = "I am sorry again for the trouble."  # At the end of the call.

    @classmethod
    def greeting(cls, name: str, appliance: str, slot: str) -> str:
        return (f"Hello {name}, this is the repair service about your {appliance} visit tomorrow,"
                f" {cls.SPOKEN[slot]}. {cls.MENU}")

    @classmethod
    def confirm_time(cls, slot: str) -> str:
        return f"Thank you. Your visit is tomorrow, {cls.SPOKEN[slot]}. Tell me if another time would suit you better."

    @classmethod
    def ask_time(cls, open_slots: list[str], keep: str | None, part: str | None = None) -> str:
        """Offer only what is really open, plus the customer's own slot if they may keep it."""
        offers, after = [cls.SPOKEN[slot] for slot in open_slots], cls.PART[part]
        if offers:
            text = f"Tomorrow{after} I can offer {' or '.join(offers)}."
        else:
            text = f"There is nothing {'else ' if keep else ''}open tomorrow{after}."
        choices = "Which other day would suit you" if not offers else "Which would you like, or which other day"
        return f"{text} {choices}" + (f", or shall I keep {cls.SPOKEN[keep]}?" if keep else "?")

    @classmethod
    def slot_full(cls, slot: str) -> str:
        return f"Sorry, {cls.SPOKEN[slot]} is full tomorrow. I have noted that you wanted it, but I cannot promise it."

    @classmethod
    def ask_details(cls, missing: list[str]) -> str:
        questions = {
            "problem": "what is wrong with the appliance",
            "landmark": "what is a landmark near your home",
        }
        return f"Please tell me: {', and '.join(questions[m] for m in missing)}?"

    @classmethod
    def confirmed(cls, slot: str) -> str:
        return f"Your visit is confirmed for tomorrow, {cls.SPOKEN[slot]}. Thank you. Goodbye."

    @classmethod
    def another_day(cls, day: str, slot: str | None) -> str:
        day += f", {cls.SPOKEN[slot]}" if slot else ""
        return f"I have released tomorrow's visit. Our office will contact you to fix a time for: {day}. Goodbye."

    # --- A new customer's first call ---

    NEW_GREETING = "Hello, this is the repair service. You asked us about a repair."
    WHICH_DAY = "Which other day would suit you?"
    JUST_TAKEN = "Sorry, that time has just been taken."
    NOT_NEEDED = "All right, I have closed your request. Thank you. Goodbye."
    NEW_TO_HUMAN = "A colleague will call you to finish this. Nothing is booked yet. Goodbye."
    ON_WAITING_LIST = "on our waiting list"

    @classmethod
    def thanks(cls, name: str) -> str:
        return f"Thank you, {name}."

    @classmethod
    def ask_new(cls, missing: list[str], appliance: str | None) -> str:
        questions = {
            "customer": "may I have your name",
            "appliance": "which appliance needs repair",
            "problem": f"what is wrong with the {appliance}",
            "address": "what is your address, with a landmark nearby",
        }
        text = ", and ".join(questions[m] for m in missing)
        return f"{text[0].upper()}{text[1:]}?"

    @classmethod
    def offer(cls, open_slots: list[str]) -> str:
        which = "that" if len(open_slots) == 1 else "one of those"
        return f"Tomorrow I can offer {' or '.join(cls.SPOKEN[slot] for slot in open_slots)}. Would you like {which}, or another day?"

    @classmethod
    def nothing_free(cls, appliance: str) -> str:
        return (f"Tomorrow is full for a {appliance} repair. Would another day suit you, or shall I put you on our"
                " waiting list?")

    @classmethod
    def when(cls, slot: str | None, day: str | None) -> str:
        return ", ".join(part for part in (day or "tomorrow", cls.SPOKEN.get(slot)) if part)

    @classmethod
    def read_back(cls, details: list[str]) -> str:
        return f"Let me check: {', '.join(details)}. Press 1 if this is right, or tell me what to change."

    @classmethod
    def near(cls, landmark: str) -> str:
        placed = ("near", "opposite", "behind", "beside", "next to", "in front of", "above", "below")
        return landmark if landmark.lower().startswith(placed) else f"near {landmark}"

    @classmethod
    def booked(cls, slot: str) -> str:
        return f"Thank you. Your visit is booked for tomorrow, {cls.SPOKEN[slot]}. We will call you again to confirm it. Goodbye."

    @classmethod
    def office_will_call(cls, day: str | None) -> str:
        start = f"I have noted that you want: {day}." if day else "You are on our waiting list."
        return f"Thank you. {start} Our office will contact you to fix a time. Goodbye."


class Hindi:
    SPOKEN = {
        "9-11": "सुबह 9 से 11 बजे", "11-1": "सुबह 11 से दोपहर 1 बजे",
        "2-4": "दोपहर 2 से 4 बजे", "4-6": "शाम 4 से 6 बजे",
    }
    PART = {"before_lunch": " lunch से पहले", "after_lunch": " lunch के बाद", None: ""}

    MENU = "कल की visit confirm करने के लिए 1 दबाएँ, cancel करने के लिए 2, और समय बदलने के लिए 3 दबाएँ।"
    NOT_HOME_MENU = (
        "ठीक है, यह visit confirm नहीं की जाएगी। Cancel करने के लिए 2 दबाएँ, या दूसरा समय चुनने के लिए 3।"
    )
    NOT_UNDERSTOOD = "माफ़ कीजिए, समझ नहीं आया।"
    CANCELLED = "आपकी visit cancel हो गई है। बताने के लिए धन्यवाद। नमस्ते।"
    DANGER = (
        "कृपया appliance का इस्तेमाल तुरंत बंद कर दें। अगर उस तक पहुँचना सुरक्षित हो, तो switch बंद करके plug निकाल दें,"
        " और उससे दूर रहें। हमारी टीम को अभी ख़बर दी जा रही है। अगर आग, धुआँ या gas की smell हो, तो वहाँ से दूर चले जाएँ"
        " और 112 पर call करें।"
    )
    DO_NOT_CALL = "आपको हुई परेशानी के लिए माफ़ी चाहते हैं। अब हम आपको दोबारा call नहीं करेंगे। नमस्ते।"
    REST_NOT_KNOWN = "इससे ज़्यादा जानकारी अभी नहीं है, इसलिए आपका सवाल हमारी टीम को भेजा जा रहा है।"
    NO_ANSWER_KNOWN = "यह जानकारी अभी नहीं है, इसलिए आपका सवाल हमारी टीम को भेजा जा रहा है।"
    TO_HUMAN = "हमारी टीम का एक सदस्य इसे देखेगा। तब तक आपकी मौजूदा booking confirm नहीं मानी जाएगी। नमस्ते।"
    FAILED = (
        "माफ़ कीजिए, अभी एक technical problem है, इसलिए आगे की बात हमारी टीम का एक सदस्य सँभालेगा। नमस्ते।"
    )

    NOTICED = {
        "frustrated": "आपकी परेशानी समझ में आती है, इसके लिए माफ़ी चाहते हैं।",
        "confused": "कोई बात नहीं, एक-एक करके बात करते हैं।",
        "busy": "बस एक मिनट लगेगा।",
    }
    STILL_NOT_UNDERSTOOD = "माफ़ी चाहते हैं, बात अभी भी समझ नहीं आई।"
    SORRY_AGAIN = "परेशानी के लिए एक बार फिर माफ़ी चाहते हैं।"

    @classmethod
    def greeting(cls, name: str, appliance: str, slot: str) -> str:
        return (f"नमस्ते {name} जी, यह repair service से call है। कल {cls.SPOKEN[slot]} आपके यहाँ {appliance} की visit है।"
                f" {cls.MENU}")

    @classmethod
    def confirm_time(cls, slot: str) -> str:
        return f"धन्यवाद। आपकी visit कल {cls.SPOKEN[slot]} है। कोई और समय बेहतर हो तो बताइए।"

    @classmethod
    def ask_time(cls, open_slots: list[str], keep: str | None, part: str | None = None) -> str:
        offers, after = [cls.SPOKEN[slot] for slot in open_slots], cls.PART[part]
        if offers:
            text = f"कल{after} {' या '.join(offers)} का समय खाली है। आपको कौन सा समय ठीक रहेगा, या कोई और दिन"
        else:
            text = f"कल{after} कोई {'और ' if keep else ''}समय खाली नहीं है। कौन सा और दिन ठीक रहेगा"
        return text + (f", या {cls.SPOKEN[keep]} का समय ही रखें?" if keep else "?")

    @classmethod
    def slot_full(cls, slot: str) -> str:
        return (f"माफ़ कीजिए, कल {cls.SPOKEN[slot]} का समय भर चुका है।"
                " आपकी पसंद note कर ली गई है, पर इसका वादा नहीं कर सकते।")

    @classmethod
    def ask_details(cls, missing: list[str]) -> str:
        questions = {
            "problem": "appliance में क्या ख़राबी है",
            "landmark": "आपके घर के पास कौन सा landmark है",
        }
        return f"कृपया बताइए: {', और '.join(questions[m] for m in missing)}?"

    @classmethod
    def confirmed(cls, slot: str) -> str:
        return f"आपकी visit कल {cls.SPOKEN[slot]} के लिए confirm हो गई है। धन्यवाद। नमस्ते।"

    @classmethod
    def another_day(cls, day: str, slot: str | None) -> str:
        day += f", {cls.SPOKEN[slot]}" if slot else ""
        return f"कल की visit हटा दी गई है। {day} का समय तय करने के लिए हमारा office आपसे संपर्क करेगा। नमस्ते।"

    # --- A new customer's first call ---

    NEW_GREETING = "नमस्ते, यह repair service से call है। आपने repair के बारे में पूछा था।"
    WHICH_DAY = "कौन सा और दिन ठीक रहेगा?"
    JUST_TAKEN = "माफ़ कीजिए, वह समय अभी-अभी भर गया।"
    NOT_NEEDED = "ठीक है, आपकी request बंद कर दी गई है। धन्यवाद। नमस्ते।"
    NEW_TO_HUMAN = "इसे पूरा करने के लिए हमारी टीम का एक सदस्य आपको call करेगा। अभी कुछ book नहीं हुआ है। नमस्ते।"
    ON_WAITING_LIST = "waiting list में"

    @classmethod
    def thanks(cls, name: str) -> str:
        return f"धन्यवाद {name} जी।"

    @classmethod
    def ask_new(cls, missing: list[str], appliance: str | None) -> str:
        questions = {
            "customer": "आपका नाम क्या है",
            "appliance": "कौन सा appliance ठीक करवाना है",
            "problem": f"{appliance} में क्या ख़राबी है",
            "address": "आपका पता क्या है, पास के landmark के साथ",
        }
        return f"{', और '.join(questions[m] for m in missing)}?"

    @classmethod
    def offer(cls, open_slots: list[str]) -> str:
        return f"कल {' या '.join(cls.SPOKEN[slot] for slot in open_slots)} का समय खाली है। यह ठीक रहेगा, या कोई और दिन?"

    @classmethod
    def nothing_free(cls, appliance: str) -> str:
        return f"{appliance} repair के लिए कल कोई समय खाली नहीं है। कोई और दिन ठीक रहेगा, या आपका नाम waiting list में लिख लें?"

    @classmethod
    def when(cls, slot: str | None, day: str | None) -> str:
        return " ".join(part for part in (day or "कल", cls.SPOKEN.get(slot)) if part)

    @classmethod
    def read_back(cls, details: list[str]) -> str:
        return f"एक बार check कर लेते हैं: {', '.join(details)}। सही है तो 1 दबाएँ, या बताइए क्या बदलना है।"

    @classmethod
    def near(cls, landmark: str) -> str:
        return f"landmark {landmark}"

    @classmethod
    def booked(cls, slot: str) -> str:
        return f"धन्यवाद। आपकी visit कल {cls.SPOKEN[slot]} के लिए book हो गई है। Confirm करने के लिए हम आपको फिर call करेंगे। नमस्ते।"

    @classmethod
    def office_will_call(cls, day: str | None) -> str:
        start = f"आपकी पसंद note कर ली गई है: {day}।" if day else "आपका नाम waiting list में लिख लिया गया है।"
        return f"धन्यवाद। {start} समय तय करने के लिए हमारा office आपसे संपर्क करेगा। नमस्ते।"


class EnglishShort(English):
    MENU = "Press 1 to confirm, 2 to cancel, 3 to reschedule."
    NOT_HOME_MENU = "Not confirmed. Press 2 to cancel, 3 for another time."

    @classmethod
    def confirm_time(cls, slot: str) -> str:
        return f"Your visit is tomorrow, {cls.SPOKEN[slot]}."

    @classmethod
    def ask_time(cls, open_slots: list[str], keep: str | None, part: str | None = None) -> str:
        after, or_keep = cls.PART[part], f", or keep {cls.SPOKEN[keep]}?" if keep else "?"
        if open_slots:
            return f"Tomorrow{after}: {' or '.join(cls.SPOKEN[s] for s in open_slots)}. Which one, or another day{or_keep}"
        return f"Nothing {'else ' if keep else ''}open tomorrow{after}. Which other day{or_keep}"

    @classmethod
    def ask_details(cls, missing: list[str]) -> str:
        questions = {"problem": "what is wrong", "landmark": "a landmark near you"}
        text = ", and ".join(questions[m] for m in missing)
        return f"{text[0].upper()}{text[1:]}?"

    @classmethod
    def confirmed(cls, slot: str) -> str:
        return f"Confirmed for tomorrow, {cls.SPOKEN[slot]}. Goodbye."


class EnglishSimple(English):
    MENU = (
        "A technician is coming to your home tomorrow. If that is fine, press 1. If you do not want the visit, press 2."
        " If you want another time, press 3."
    )
    NOT_HOME_MENU = (
        "The visit is not confirmed, because an adult must be at home. If you do not want it any more, press 2."
        " If you want another time, press 3."
    )
    EXAMPLE = {
        "problem": "For example, it does not start, or it makes a noise.",
        "landmark": "For example, a temple, a shop or a bank.",
    }

    @classmethod
    def confirm_time(cls, slot: str) -> str:
        return f"The visit is tomorrow, {cls.SPOKEN[slot]}."

    @classmethod
    def ask_time(cls, open_slots: list[str], keep: str | None, part: str | None = None) -> str:
        after, or_keep = cls.PART[part], f", or shall I keep {cls.SPOKEN[keep]}?" if keep else "?"
        times = " or ".join(cls.SPOKEN[slot] for slot in open_slots)
        if not open_slots:
            text = f"Nothing {'else ' if keep else ''}is free tomorrow{after}. Which other day suits you"
        elif len(open_slots) == 1:
            text = f"Tomorrow{after}, {times} is free. Does that suit you, or would you like another day"
        else:
            text = f"Tomorrow{after}, you can have {times}. Which one suits you, or would you like another day"
        return f"Let us choose a time first. {text}{or_keep}"

    @classmethod
    def ask_details(cls, missing: list[str]) -> str:
        questions = {
            "problem": "What is wrong with the appliance?",
            "landmark": "Which well-known place is near your home? It helps the technician find you.",
        }
        return " ".join(f"{questions[m]} {cls.EXAMPLE[m]}" for m in missing)

    @classmethod
    def confirmed(cls, slot: str) -> str:
        return (f"Your visit is confirmed for tomorrow, {cls.SPOKEN[slot]}. Please make sure an adult is at home."
                " You do not need to do anything else. Goodbye.")


class HindiShort(Hindi):
    MENU = "Confirm के लिए 1, cancel के लिए 2, समय बदलने के लिए 3 दबाएँ।"
    NOT_HOME_MENU = "Visit confirm नहीं की। Cancel के लिए 2, दूसरे समय के लिए 3 दबाएँ।"

    @classmethod
    def confirm_time(cls, slot: str) -> str:
        return f"आपकी visit कल {cls.SPOKEN[slot]} है।"

    @classmethod
    def ask_time(cls, open_slots: list[str], keep: str | None, part: str | None = None) -> str:
        after, or_keep = cls.PART[part], f", या {cls.SPOKEN[keep]} ही रखें?" if keep else "?"
        if open_slots:
            return f"कल{after}: {' या '.join(cls.SPOKEN[s] for s in open_slots)}। कौन सा समय, या कोई और दिन{or_keep}"
        return f"कल{after} कोई {'और ' if keep else ''}समय खाली नहीं। कौन सा दिन{or_keep}"

    @classmethod
    def ask_details(cls, missing: list[str]) -> str:
        questions = {"problem": "क्या ख़राबी है", "landmark": "पास का landmark"}
        return f"{', और '.join(questions[m] for m in missing)}?"

    @classmethod
    def confirmed(cls, slot: str) -> str:
        return f"कल {cls.SPOKEN[slot]} के लिए confirm हो गया। नमस्ते।"


class HindiSimple(Hindi):
    MENU = (
        "कल आपके घर technician की visit है। ठीक है तो 1 दबाएँ। Visit नहीं चाहिए तो 2 दबाएँ।"
        " दूसरा समय चाहिए तो 3 दबाएँ।"
    )
    NOT_HOME_MENU = (
        "Visit confirm नहीं की गई, क्योंकि घर पर किसी बड़े का होना ज़रूरी है। Visit नहीं चाहिए तो 2 दबाएँ।"
        " दूसरा समय चाहिए तो 3 दबाएँ।"
    )
    EXAMPLE = {
        "problem": "जैसे, चालू नहीं होता, या आवाज़ करता है।",
        "landmark": "जैसे, मंदिर, दुकान या bank।",
    }

    @classmethod
    def confirm_time(cls, slot: str) -> str:
        return f"Visit कल {cls.SPOKEN[slot]} है।"

    @classmethod
    def ask_time(cls, open_slots: list[str], keep: str | None, part: str | None = None) -> str:
        after, or_keep = cls.PART[part], f", या {cls.SPOKEN[keep]} ही रखें?" if keep else "?"
        times = " या ".join(cls.SPOKEN[slot] for slot in open_slots)
        if not open_slots:
            text = f"कल{after} कोई {'और ' if keep else ''}समय खाली नहीं है। कौन सा दिन ठीक रहेगा"
        elif len(open_slots) == 1:
            text = f"कल{after} {times} का समय खाली है। यह ठीक रहेगा, या कोई और दिन"
        else:
            text = f"कल{after} {times} का समय मिल सकता है। कौन सा ठीक रहेगा, या कोई और दिन"
        return f"पहले समय तय करते हैं। {text}{or_keep}"

    @classmethod
    def ask_details(cls, missing: list[str]) -> str:
        questions = {
            "problem": "Appliance में क्या ख़राबी है?",
            "landmark": "आपके घर के पास कौन सी जानी-मानी जगह है? इससे technician को घर ढूँढने में आसानी होगी।",
        }
        return " ".join(f"{questions[m]} {cls.EXAMPLE[m]}" for m in missing)

    @classmethod
    def confirmed(cls, slot: str) -> str:
        return (f"आपकी visit कल {cls.SPOKEN[slot]} के लिए confirm हो गई है। घर पर किसी बड़े का होना ज़रूरी है।"
                " और कुछ करने की ज़रूरत नहीं है। नमस्ते।")


VERSIONS = {
    "english": {"normal": English, "short": EnglishShort, "simple": EnglishSimple},
    "hindi": {"normal": Hindi, "short": HindiShort, "simple": HindiSimple},
}
EXAMPLES = [*EnglishSimple.EXAMPLE.values(), *HindiSimple.EXAMPLE.values()]


def lines(language: str, version: str = "normal") -> type[English] | type[Hindi]:
    return VERSIONS[language][version]


def without_examples(line: str) -> str:
    """The agent's line as the model may see it, so "a temple" can only come from the customer."""
    for example in EXAMPLES:
        line = line.replace(example, "")
    return " ".join(line.split())
