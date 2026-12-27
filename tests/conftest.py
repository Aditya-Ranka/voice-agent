"""Shared test setup: a seeded temporary schema, with each test's changes undone."""

import os
import uuid
from contextlib import contextmanager

os.environ["LANGSMITH_TRACING"] = "false"  # Before our imports: tests should not send traces.

import pytest

from voice_agent.db import postgres


@contextmanager
def seeded_schema():
    name = f"test_{uuid.uuid4().hex[:8]}"
    with postgres.connect() as admin:
        admin.execute(f"CREATE SCHEMA {name}")
        admin.commit()
        try:
            with postgres.connect(name) as conn:
                postgres.seed(conn)
            yield name
        finally:
            admin.execute(f"DROP SCHEMA {name} CASCADE")
            admin.commit()  # Now, because a failing test would roll this back.


@pytest.fixture(scope="module")
def shared_conn():
    with seeded_schema() as name, postgres.connect(name) as conn:
        yield conn


@pytest.fixture
def db(shared_conn):
    """Fresh mock data for every test, because each test's changes are undone."""
    shared_conn.execute("SELECT 1")  # Opens the transaction that the rollback undoes.
    yield shared_conn
    shared_conn.rollback()


class Collection(dict):
    """Stands in for a MongoDB collection."""

    def replace_one(self, query, doc, upsert):
        assert upsert
        self[query["_id"]] = doc
