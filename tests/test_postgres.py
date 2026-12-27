"""The booking rules, tested on the real database in temporary schemas."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from psycopg import errors

from conftest import seeded_schema
from voice_agent.db import postgres

MOVE = "UPDATE schedule SET technician_id = %s, slot = %s, status = 'held' WHERE visit_id = %s"


def count(db, table):
    return db.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]


def test_mock_data_matches_the_assignment(db):
    assert count(db, "technicians") == 3
    assert count(db, "visits") == 10
    assert count(db, "waiting_list") == 4


def test_tomorrow_starts_fully_booked_with_skilled_technicians(db):
    assert count(db, "technician_slots") == count(db, "schedule") == 10
    unskilled = db.execute(
        "SELECT v.id FROM schedule s JOIN visits v ON v.id = s.visit_id"
        " JOIN technicians t ON t.id = s.technician_id WHERE v.appliance <> ALL (t.skills)"
    ).fetchall()
    assert unskilled == []


def test_double_booking_is_rejected(db):
    """A new visit cannot take a slot that already has one."""
    visit = db.execute(
        "INSERT INTO visits (customer_id, appliance) VALUES (11, 'washing machine') RETURNING id"
    ).fetchone()["id"]
    with pytest.raises(errors.UniqueViolation) as error:
        db.execute(
            "INSERT INTO schedule (visit_id, technician_id, visit_date, slot) VALUES (%s, 1, %s, '9-11')",
            (visit, postgres.tomorrow()),
        )
    assert error.value.diag.constraint_name == "no_double_booking"


def test_moving_onto_a_booked_slot_is_rejected(db):
    with pytest.raises(errors.UniqueViolation) as error:
        db.execute(MOVE, (1, "9-11", 3))
    assert error.value.diag.constraint_name == "no_double_booking"


def test_one_visit_cannot_have_two_bookings(db):
    db.execute("DELETE FROM schedule WHERE visit_id = 1")
    with pytest.raises(errors.UniqueViolation) as error:
        db.execute(
            "INSERT INTO schedule (visit_id, technician_id, visit_date, slot) VALUES (3, 1, %s, '9-11')",
            (postgres.tomorrow(),),
        )
    assert error.value.diag.constraint_name == "schedule_pkey"


def test_visit_can_move_to_a_freed_slot(db):
    db.execute("DELETE FROM schedule WHERE visit_id = 1")
    assert db.execute(MOVE, (1, "9-11", 3)).rowcount == 1
    assert count(db, "schedule") == 9


def test_technician_cannot_be_booked_outside_their_hours(db):
    with pytest.raises(errors.ForeignKeyViolation) as error:
        db.execute(MOVE, (2, "4-6", 7))
    assert error.value.diag.constraint_name == "technician_works_then"


def test_each_turn_of_a_call_is_saved_once(db):
    save = "INSERT INTO call_responses (call_id, turn, visit_id, kind, reply) VALUES ('c1', %s, 1, %s, %s)"
    db.execute(save, (1, "wrong_key", "7"))
    db.execute(save, (2, "key", "1"))
    assert count(db, "call_responses") == 2
    with pytest.raises(errors.UniqueViolation):
        db.execute(save, (2, "key", "1"))


def test_two_calls_racing_for_one_freed_slot_have_one_winner():
    """Two connections ask at the same moment, as two live calls would."""
    with seeded_schema() as name:
        with postgres.connect(name) as conn:
            conn.execute("DELETE FROM schedule WHERE visit_id = 1")
        start = Barrier(2, timeout=30)

        def take_slot(visit_id):
            with postgres.connect(name) as conn:
                start.wait()
                try:
                    conn.execute(MOVE, (1, "9-11", visit_id))
                    conn.commit()
                    return "won"
                except errors.UniqueViolation:
                    return "rejected"

        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(take_slot, [3, 10])) == ["rejected", "won"]

        with postgres.connect(name) as conn:
            # The loser keeps its old slot, so 9 bookings remain.
            assert count(conn, "schedule") == 9


def test_a_free_slot_needs_a_technician_with_the_skill(db):
    """Visit 5 (air conditioner, Sunita's 9-11) leaves. Only her skills can use that slot."""
    db.execute("DELETE FROM schedule WHERE visit_id = 5")
    assert postgres.open_slots(db, 7) == ["9-11"]  # Air conditioner: Sunita can.
    assert postgres.open_slots(db, 3) == []  # Washing machine: she cannot.
    assert not postgres.hold_slot(db, 3, "9-11")
    assert postgres.hold_slot(db, 7, "9-11")
