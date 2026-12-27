"""The structured JSON that every customer reply is turned into."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Slot = Literal["9-11", "11-1", "2-4", "4-6"]
Said = Literal["yes", "no", "not_said"]  # Words, not true/false/null: Groq rejects a reply with a stray null.
FLAGS = ("busy", "confused", "frustrated")  # How the customer is on this call.


class CustomerReply(BaseModel):
    """What a customer said. Anything they did not say is null, never guessed."""

    # No defaults: strict JSON needs every field present, even when it is null.
    model_config = ConfigDict(extra="forbid")

    # First, because the model fills the fields in order: once it has noted confusion, it no longer
    # takes "What do you mean?" for a question to look up.
    busy: Said = Field(description="They have no time to talk now")
    confused: Said = Field(description="They do not understand the call or what the agent asks")
    frustrated: Said = Field(description="They are annoyed with the service or its calls")
    intent: Literal["confirm", "cancel", "reschedule", "not_home", "question", "other"]
    appliance: str | None = Field(description="Appliance in English, e.g. washing machine")
    problem: str | None = Field(description="The fault, in short English")
    landmark: str | None = Field(description="Address landmark, as the customer said it")
    preferred_date: str | None = Field(
        description="Exactly 'tomorrow' if they mean tomorrow; another day in their words; null if no day was named"
    )
    preferred_slot: Slot | None = Field(description="Only if the time clearly fits one slot")
    part_of_day: Literal["before_lunch", "after_lunch"] | None = Field(
        description="If they named only a part of the day"
    )
    slot_is_vague: bool = Field(description="True only if they mentioned a time but no single slot is clear")
    is_urgent: bool = Field(description="True for danger: burning smell, smoke, sparks, shock, gas")
    question: str | None = Field(description="Information they want about the service, in English; null if they ask what the call or the agent means")
    do_not_call: bool = Field(description="True if they asked not to be called again")
    language: Literal["hindi", "english", "hinglish"]


class NewCustomerReply(CustomerReply):
    """A reply in a new customer's first call, where we also need to know who they are."""

    name: str | None = Field(description="The customer's own name, in English letters")
    address: str | None = Field(description="House and street or area, in English letters, without the landmark")


class FaqChoice(BaseModel):
    """Which of the entries found answer the question. The agent then reads those out."""

    model_config = ConfigDict(extra="forbid")

    entries: list[int] = Field(description="Numbers of the entries that help, best first; empty if none do")
    complete: bool = Field(description="True only if those entries fully answer the question")


class Judgement(BaseModel):
    """The judge's view of one case."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    urgency: Literal["low", "medium", "high"]
    clear: bool = Field(description="False if a person should check what the customer wants")
    reason: str = Field(description="One short sentence")


class Judgements(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cases: list[Judgement] = Field(description="Exactly one for every case given")
