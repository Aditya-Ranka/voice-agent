"""MongoDB: transcripts, extracted JSON and decision logs.

Every document has a fixed _id built from the call ID, so repeating a step after a
crash replaces the document instead of adding a second one.
"""

from datetime import UTC, datetime

from pymongo import MongoClient
from pymongo.database import Database

from voice_agent.config import require


def client() -> MongoClient:
    return MongoClient(require("MONGODB_URI"), serverSelectionTimeoutMS=15000)


def _save(db: Database, collection: str, doc_id: str, fields: dict) -> None:
    doc = {"_id": doc_id, **fields, "saved_at": datetime.now(UTC)}
    db[collection].replace_one({"_id": doc_id}, doc, upsert=True)


def _enquiry(enquiry_id: int | None) -> dict:
    """Only a new customer's first call has one."""
    return {"enquiry_id": enquiry_id} if enquiry_id else {}


def save_transcript(db: Database, call_id: str, visit_id: int | None, outcome: str, turns: list[dict],
                    profile: dict[str, bool], enquiry_id: int | None = None) -> None:
    _save(db, "transcripts", call_id,
          {"visit_id": visit_id, **_enquiry(enquiry_id), "outcome": outcome, "profile": profile, "turns": turns})


def save_extraction(db: Database, call_id: str, turn: int, visit_id: int | None, reply: str, extracted: dict,
                    enquiry_id: int | None = None) -> None:
    _save(db, "extractions", f"{call_id}:{turn}",
          {"call_id": call_id, "turn": turn, "visit_id": visit_id, **_enquiry(enquiry_id), "reply": reply, "extracted": extracted})


def log_decision(
    db: Database, run_id: str, about: str, *, visit_id: int | None, decision: str, reason: str,
    sent_to_human: bool, blocking: bool, enquiry_id: int | None = None,
) -> None:
    """`run_id` is the call or the scheduling run; `about` is what was decided within it."""
    _save(db, "decision_logs", f"{run_id}:{about}",
          {"run_id": run_id, "visit_id": visit_id, **_enquiry(enquiry_id), "decision": decision, "reason": reason,
           "sent_to_human": sent_to_human, "blocking": blocking})


def sent_to_human(db: Database, run_id: str | None = None) -> list[dict]:
    """Every case passed to a person, oldest first; or only those of one call."""
    query = {"sent_to_human": True} | ({"run_id": run_id} if run_id else {})
    return list(db.decision_logs.find(query).sort("saved_at"))
