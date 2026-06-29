"""
Postgres-backed LangGraph checkpointer (not in-memory), so a paused
interrupt() survives process restarts and can be resumed from any instance.

Uses a psycopg (v3) connection POOL via `langgraph-checkpoint-postgres` --
a single bare connection is not enough here: most Postgres providers (and
even local installs with idle timeouts) will close an idle connection after
a while, and a single long-lived connection has no way to notice and
reconnect. The pool's `check=ConnectionPool.check_connection` validates
connections before handing them out and transparently replaces dead ones,
so a connection drop just looks like a brief delay instead of every
subsequent request failing with "SSL connection has been closed
unexpectedly" until the process is restarted.

This is a separate connection (pool) from the SQLAlchemy/psycopg2 one used
for the `users` table. Creates its own tables (checkpoints, checkpoint_blobs,
checkpoint_writes) -- no conflict.
"""
import os

_checkpointer = None
_pool = None


def get_checkpointer(database_url: str = None):
    global _checkpointer, _pool
    if _checkpointer is None:
        from psycopg_pool import ConnectionPool
        from langgraph.checkpoint.postgres import PostgresSaver

        database_url = database_url or os.environ["DATABASE_URL"]
        _pool = ConnectionPool(
            conninfo=database_url,
            max_size=10,
            kwargs={"autocommit": True, "prepare_threshold": 0},
            check=ConnectionPool.check_connection,  # validates/replaces dead connections
            open=True,
        )
        saver = PostgresSaver(_pool)
        saver.setup()  # idempotent: creates checkpoint tables if missing
        _checkpointer = saver
    return _checkpointer
