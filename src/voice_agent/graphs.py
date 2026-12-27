"""Opens a graph on the real databases, for the commands, the workers and the API."""

from contextlib import contextmanager

from langgraph.checkpoint.postgres import PostgresSaver

from voice_agent.db import mongo, postgres


@contextmanager
def open_graph(kind, schema: str = "public", mongo_name: str = "voice_agent"):
    """`kind` is CallGraph or ScheduleGraph.

    Saved call states get their own schema, because Supabase's web API can see `public`.
    """
    with (
        postgres.connect(schema, autocommit=True) as pg,
        postgres.connect("langgraph", autocommit=True) as saver_conn,
        mongo.client() as client,
    ):
        saver_conn.execute("CREATE SCHEMA IF NOT EXISTS langgraph")
        saver = PostgresSaver(saver_conn)
        saver.setup()
        yield kind(pg, client[mongo_name]).compile(saver)
