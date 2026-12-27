"""PostgreSQL: connecting, loading the mock data, and what a call reads and writes."""

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
from psycopg import errors, sql
from psycopg.rows import dict_row

from voice_agent.config import require

ROOT = Path(__file__).parents[3]
LEFT_OUT = 10  # In the demo data this visit is missing, so a new customer can become the 10th.


class SlotTaken(Exception):
    pass


def connect(schema: str = "public", autocommit: bool = False) -> psycopg.Connection:
    """Open a connection. Tests pass their own schema, so they never see the real tables."""
    conn = psycopg.connect(
        require("DATABASE_URL"), row_factory=dict_row, connect_timeout=15, autocommit=autocommit
    )
    # Supabase keeps pgvector's type and operators in the "extensions" schema.
    conn.execute(sql.SQL("SET search_path TO {}, extensions").format(sql.Identifier(schema)))
    conn.execute("SET statement_timeout = '15s'")
    conn.commit()  # Otherwise a later rollback would undo these settings.
    return conn


def tomorrow() -> date:
    """Tomorrow in India, wherever this runs."""
    return datetime.now(ZoneInfo("Asia/Kolkata")).date() + timedelta(days=1)


def json_seed() -> dict:
    return json.loads((ROOT / "data/seed.json").read_text())


def seed(conn: psycopg.Connection, reset: bool = False, demo: bool = False) -> date:
    """Create the tables and load the mock data for tomorrow. Returns that date.

    `demo` leaves out one visit, which frees a slot for a new customer's first call.
    One transaction, so a failure part-way leaves the database as it was.
    """
    data = json_seed()
    if demo:
        data["visits"] = [visit for visit in data["visits"] if visit["id"] != LEFT_OUT]
    day = tomorrow()

    with conn.transaction(), conn.cursor() as cur:
        if reset:
            cur.execute(
                "DROP TABLE IF EXISTS faq_chunks, schedule, call_responses, enquiries, waiting_list, visits,"
                " technician_slots, technicians, customers"
            )
            cur.execute("DROP TYPE IF EXISTS slot")
        cur.execute((ROOT / "sql/schema.sql").read_text())

        cur.executemany(
            "INSERT INTO technicians (id, name, skills) VALUES (%(id)s, %(name)s, %(skills)s)",
            data["technicians"],
        )
        cur.executemany(
            "INSERT INTO technician_slots VALUES (%s, %s, %s)",
            [(t["id"], day, slot) for t in data["technicians"] for slot in t["slots"]],
        )
        cur.executemany(
            "INSERT INTO customers (id, name, phone, language, address)"
            " VALUES (%(id)s, %(name)s, %(phone)s, %(language)s, %(address)s)",
            # No real Indian number starts with 0000, so nobody can be called by mistake.
            [{**c, "phone": f"+91000000{c['id']:04}"} for c in data["visits"] + data["waiting_list"]],
        )
        # In the mock data, a visit and its customer share an ID.
        cur.executemany(
            "INSERT INTO visits (id, customer_id, appliance) VALUES (%(id)s, %(id)s, %(appliance)s)",
            data["visits"],
        )
        cur.executemany(
            "INSERT INTO schedule (visit_id, technician_id, visit_date, slot) VALUES (%s, %s, %s, %s)",
            [(v["id"], v["technician_id"], day, v["slot"]) for v in data["visits"]],
        )
        cur.executemany(
            "INSERT INTO waiting_list (id, customer_id, appliance, problem, waiting_since)"
            " VALUES (%s, %s, %s, %s, %s)",
            [
                (w["id"], w["id"], w["appliance"], w["problem"], day - timedelta(days=w["days_waiting"] + 1))
                for w in data["waiting_list"]
            ],
        )
        # We chose those IDs ourselves, so move the counters past them for later rows.
        for table in ("customers", "visits", "waiting_list"):
            cur.execute(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), max(id)) FROM {table}")
    return day


# What a call needs. Each function is its own transaction, and doing one twice changes
# nothing, because LangGraph may run a step again after a crash.


def load_booking(conn: psycopg.Connection, visit_id: int) -> dict | None:
    """The visit, its customer and its slot, or None if it has no booking."""
    return conn.execute(
        "SELECT c.id AS customer_id, c.name, c.language, c.do_not_call, v.appliance, v.problem, v.landmark, s.slot"
        " FROM schedule s JOIN visits v ON v.id = s.visit_id JOIN customers c ON c.id = v.customer_id"
        " WHERE s.visit_id = %s",
        (visit_id,),
    ).fetchone()


def save_response(conn, call_id: str, turn: int, visit_id: int | None, kind: str, reply: str | None,
                  enquiry_id: int | None = None) -> None:
    conn.execute(
        "INSERT INTO call_responses (call_id, turn, visit_id, enquiry_id, kind, reply) VALUES (%s, %s, %s, %s, %s, %s)"
        " ON CONFLICT (call_id, turn) DO NOTHING",
        (call_id, turn, visit_id, enquiry_id, kind, reply),
    )


# Free slots on the same day, with a technician who can repair this appliance.
FREE_SLOTS = """
    FROM schedule mine
    JOIN visits v ON v.id = mine.visit_id
    JOIN technicians t ON v.appliance = ANY (t.skills)
    JOIN technician_slots ts ON ts.technician_id = t.id AND ts.visit_date = mine.visit_date
    WHERE mine.visit_id = %(visit)s
      AND NOT EXISTS (SELECT FROM schedule s WHERE (s.technician_id, s.visit_date, s.slot)
                                                 = (ts.technician_id, ts.visit_date, ts.slot))
"""


def open_slots(conn, visit_id: int) -> list[str]:
    rows = conn.execute(f"SELECT DISTINCT ts.slot {FREE_SLOTS} ORDER BY ts.slot", {"visit": visit_id})
    return [row["slot"] for row in rows]


def hold_slot(conn, visit_id: int, slot: str) -> bool:
    """Move the visit to this slot at once. False if no suitable technician is free then."""
    while True:
        try:
            with conn.transaction():
                moved = conn.execute(
                    "UPDATE schedule SET technician_id = free.technician_id, slot = free.slot, status = 'held'"
                    f" FROM (SELECT ts.technician_id, ts.slot {FREE_SLOTS} AND ts.slot = %(slot)s"
                    "       ORDER BY ts.technician_id LIMIT 1) free WHERE visit_id = %(visit)s",
                    {"visit": visit_id, "slot": slot},
                )
            return moved.rowcount == 1
        except errors.UniqueViolation:
            continue  # Another call took it first. Look again: a second technician may be free.


def finish_visit(
    conn, visit_id: int, outcome: str, reason: str, *, problem: str | None, landmark: str | None,
    wanted_slot: str | None, wanted_day: str | None, do_not_call: bool,
) -> None:
    """Save how the call ended. A visit nobody agreed to keeps its slot as 'unconfirmed'."""
    with conn.transaction():
        conn.execute(
            "UPDATE visits SET problem = %s, landmark = %s, wanted_slot = %s, wanted_day = %s, status = %s"
            " WHERE id = %s",
            (problem, landmark, wanted_slot, wanted_day,
             outcome if outcome in ("cancelled", "another_day") else "open", visit_id),
        )
        if outcome in ("cancelled", "another_day"):
            conn.execute("DELETE FROM schedule WHERE visit_id = %s", (visit_id,))
        else:
            conn.execute(
                "UPDATE schedule SET status = %s, reason = %s WHERE visit_id = %s",
                ("confirmed" if outcome == "confirmed" else "unconfirmed", reason, visit_id),
            )
        if do_not_call:
            conn.execute(
                "UPDATE customers SET do_not_call = true WHERE id = (SELECT customer_id FROM visits WHERE id = %s)",
                (visit_id,),
            )


# A new customer's first call.


def new_enquiry(conn) -> int:
    """Someone asked about a repair. The number is made up, and like all of ours starts with 0000."""
    return conn.execute(
        "INSERT INTO enquiries (phone) SELECT '+91000009' || lpad((count(*) + 1)::text, 4, '0') FROM enquiries RETURNING id"
    ).fetchone()["id"]


def load_enquiry(conn, enquiry_id: int) -> dict | None:
    return conn.execute("SELECT * FROM enquiries WHERE id = %s", (enquiry_id,)).fetchone()


def close_enquiry(conn, enquiry_id: int) -> None:
    """They do not want a visit, or no more calls."""
    conn.execute("UPDATE enquiries SET status = 'closed' WHERE id = %s AND status = 'open'", (enquiry_id,))


FREE_FOR_APPLIANCE = """
    FROM technicians t
    JOIN technician_slots ts ON ts.technician_id = t.id AND ts.visit_date = %(day)s
    WHERE %(appliance)s = ANY (t.skills)
      AND NOT EXISTS (SELECT FROM schedule s WHERE (s.technician_id, s.visit_date, s.slot)
                                                 = (ts.technician_id, ts.visit_date, ts.slot))
"""


def slots_for(conn, appliance: str, day: date) -> list[str]:
    """Free slots that day with a technician who can repair this appliance."""
    rows = conn.execute(f"SELECT DISTINCT ts.slot {FREE_FOR_APPLIANCE} ORDER BY ts.slot", {"appliance": appliance, "day": day})
    return [row["slot"] for row in rows]


def is_repaired(conn, appliance: str) -> bool:
    return conn.execute("SELECT 1 FROM technicians WHERE %s = ANY (skills) LIMIT 1", (appliance,)).fetchone() is not None


def save_new_customer(
    conn, enquiry_id: int, day: date, *, name: str, language: str, address: str, appliance: str,
    problem: str | None, landmark: str | None, slot: str | None, wanted_day: str | None, wanted_slot: str | None,
) -> dict | None:
    """Turn an enquiry into a customer, with a booking, a wish for another day, or a place on the waiting list.

    All in one transaction. Returns the enquiry with its new IDs, or None, with nothing saved, if
    the slot was taken meanwhile. Doing this again returns the same customer.
    """
    details = {"enquiry": enquiry_id, "day": day, "name": name, "language": language, "address": address,
               "appliance": appliance, "problem": problem, "landmark": landmark, "slot": slot,
               "wanted_day": wanted_day, "wanted_slot": wanted_slot}
    while True:
        try:
            with conn.transaction():
                enquiry = conn.execute("SELECT * FROM enquiries WHERE id = %s FOR UPDATE", (enquiry_id,)).fetchone()
                if enquiry["customer_id"]:
                    return enquiry
                details["customer"] = conn.execute(
                    "INSERT INTO customers (name, phone, language, address)"
                    " VALUES (%(name)s, %(phone)s, %(language)s, %(address)s) RETURNING id",
                    details | {"phone": enquiry["phone"]},
                ).fetchone()["id"]
                visit_id = None
                if slot or wanted_day:
                    visit_id = conn.execute(
                        "INSERT INTO visits (customer_id, appliance, problem, landmark, wanted_day, wanted_slot, status)"
                        " VALUES (%(customer)s, %(appliance)s, %(problem)s, %(landmark)s, %(wanted_day)s, %(wanted_slot)s,"
                        "         CASE WHEN %(wanted_day)s::text IS NULL THEN 'open' ELSE 'another_day' END) RETURNING id",
                        details,
                    ).fetchone()["id"]
                else:
                    conn.execute(
                        "INSERT INTO waiting_list (customer_id, appliance, problem, waiting_since)"
                        " VALUES (%(customer)s, %(appliance)s, %(problem)s, %(day)s::date - 1)",
                        details,
                    )
                if slot:
                    booked = conn.execute(
                        "INSERT INTO schedule (visit_id, technician_id, visit_date, slot)"
                        f" SELECT %(visit)s, ts.technician_id, ts.visit_date, ts.slot {FREE_FOR_APPLIANCE}"
                        "  AND ts.slot = %(slot)s ORDER BY ts.technician_id LIMIT 1",
                        details | {"visit": visit_id},
                    )
                    if booked.rowcount == 0:
                        raise SlotTaken  # Undoes the customer and the visit.
                return conn.execute(
                    "UPDATE enquiries SET status = %s, customer_id = %s, visit_id = %s WHERE id = %s RETURNING *",
                    ("booked" if slot else "waiting", details["customer"], visit_id, enquiry_id),
                ).fetchone()
        except SlotTaken:
            return None
        except errors.UniqueViolation as error:
            if error.diag.constraint_name != "no_double_booking":
                raise
            # Another call took it first. Look again: a second technician may be free.


# What the scheduling graph reads and writes.


def load_visits(conn, day: date) -> list[dict]:
    """Every booking that day, with what the customer said in their latest call.

    Key presses are left out: the judge model once read "7" and "1" as times of day.
    """
    return conn.execute(
        """
        SELECT v.id, c.name, c.do_not_call, v.appliance, v.problem, v.wanted_slot,
               s.slot, s.technician_id, s.status, s.reason, latest.replies
        FROM schedule s
        JOIN visits v ON v.id = s.visit_id
        JOIN customers c ON c.id = v.customer_id
        LEFT JOIN LATERAL (
            SELECT array_agg(r.reply ORDER BY r.turn) FILTER (WHERE r.kind = 'speech') AS replies
            FROM call_responses r WHERE r.visit_id = v.id
            GROUP BY r.call_id ORDER BY max(r.created_at) DESC LIMIT 1
        ) latest ON true
        WHERE s.visit_date = %s ORDER BY v.id
        """,
        (day,),
    ).fetchall()


def load_waiting(conn, day: date) -> list[dict]:
    """Waiting customers without a visit yet, longest wait first."""
    return conn.execute(
        "SELECT w.id, w.customer_id, c.name, w.appliance, w.problem, %s - 1 - w.waiting_since AS days"
        " FROM waiting_list w JOIN customers c ON c.id = w.customer_id"
        " WHERE w.visit_id IS NULL AND NOT c.do_not_call ORDER BY w.waiting_since, w.id",
        (day,),
    ).fetchall()


def load_technicians(conn, day: date) -> list[dict]:
    return conn.execute(
        "SELECT t.id, t.name, t.skills, array_agg(ts.slot::text) AS slots"
        " FROM technicians t JOIN technician_slots ts ON ts.technician_id = t.id AND ts.visit_date = %s"
        " GROUP BY t.id ORDER BY t.id",
        (day,),
    ).fetchall()


def replace_schedule(conn, day: date, bookings: list[dict]) -> None:
    """Swap the whole day at once, so technicians can trade slots without clashing part-way."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("DELETE FROM schedule WHERE visit_date = %s", (day,))
        cur.executemany(
            "INSERT INTO schedule (visit_id, technician_id, visit_date, slot, status, reason)"
            " VALUES (%(visit_id)s, %(technician_id)s, %(day)s, %(slot)s, %(status)s, %(reason)s)",
            [{**booking, "day": day} for booking in bookings],
        )


def visit_for_waiting(conn, waiting: dict) -> int:
    """Give a waiting customer a visit, which takes them off the waiting list."""
    visit_id = conn.execute(
        "INSERT INTO visits (customer_id, appliance, problem) VALUES (%(customer_id)s, %(appliance)s, %(problem)s)"
        " RETURNING id",
        waiting,
    ).fetchone()["id"]
    conn.execute("UPDATE waiting_list SET visit_id = %s WHERE id = %s", (visit_id, waiting["id"]))
    return visit_id
