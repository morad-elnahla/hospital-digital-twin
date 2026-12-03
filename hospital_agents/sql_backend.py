"""Select the SQL adapter explicitly from the service's store, never from global env."""

import sqlite3


def connect(target, **kwargs):
    if hasattr(target, "transaction"):
        from hospital_agents.pg_backend import Query

        return Query(target)
    return sqlite3.connect(target, **kwargs)
