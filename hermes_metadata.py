"""Read-only access to the gateway's own metadata database.

Call-cli needs to know whether a session ended and how. That data lives in the
gateway's ``state.db``, which call-cli must never modify: every open here is
read-only, and the schema is asserted before any caller reads from it.

The schema version is accepted from a known set rather than a single value. The
structure call-cli depends on — the ``sessions`` table and its columns — was
verified identical across those versions on a real database. An unknown version is
still rejected, because accepting it would mean guessing at a structure nobody
checked.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

#: Versions whose ``sessions`` structure was verified to match ``_SESSIONS_COLUMNS``.
KNOWN_METADATA_VERSIONS = frozenset({32, 33})

_SESSIONS_COLUMNS = {
    'id': 'TEXT',
    'parent_session_id': 'TEXT',
    'end_reason': 'TEXT',
    'ended_at': 'REAL',
    'model_config': 'TEXT',
    'source': 'TEXT',
    'profile_name': 'TEXT',
}


@contextmanager
def open_readonly(home, *, timeout=0.1):
    """Yield a read-only connection to ``<home>/state.db`` after asserting its schema.

    Raises ``ValueError`` when the path is not local, the version is unknown, or the
    ``sessions`` structure differs from what call-cli reads.
    """
    home = Path(home)
    path = home / 'state.db'
    if path.is_symlink() or path.resolve().parent != home.resolve():
        raise ValueError('Metadata database must be local to the trusted home')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True,
                                 timeout=timeout, isolation_level=None)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        version = db.execute('SELECT version FROM schema_version').fetchall()
        if len(version) != 1 or version[0][0] not in KNOWN_METADATA_VERSIONS:
            raise ValueError('Unsupported metadata schema version')
        if db.execute("SELECT type FROM sqlite_master WHERE name='sessions'").fetchall() != [('table',)]:
            raise ValueError('Invalid sessions table')
        columns = {row[1]: row for row in db.execute('PRAGMA table_info(sessions)')}
        if any(name not in columns or columns[name][2] != kind
               for name, kind in _SESSIONS_COLUMNS.items()):
            raise ValueError('Unsupported sessions schema')
        if [name for name, row in columns.items() if row[5]] != ['id']:
            raise ValueError('Unsupported sessions primary key')
        yield db
