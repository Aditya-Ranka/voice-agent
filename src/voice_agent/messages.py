"""The agent's own lines, in English and Hindi. Fixed text, so it can never invent a promise or a price.

English and Hindi have the same names in them, so the call graph says `lines("hindi").MENU` and does
not care which one it got. The Hindi keeps the English words people use on such calls, and avoids verbs
that would give the agent or the customer a gender.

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


def lines(language: str) -> type[English] | type[Hindi]:
    return Hindi if language == "hindi" else English
