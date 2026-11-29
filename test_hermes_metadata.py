"""The metadata leaf accepts the versions whose structure it verified, and nothing else."""
import pathlib
import sqlite3
import tempfile
import unittest

import hermes_metadata

_SESSIONS_DDL = '''CREATE TABLE sessions (
    id TEXT NOT NULL PRIMARY KEY,
    parent_session_id TEXT,
    end_reason TEXT,
    ended_at REAL,
    model_config TEXT,
    source TEXT,
    profile_name TEXT
)'''


def _build(root, version, sessions_ddl=_SESSIONS_DDL):
    home = pathlib.Path(root)
    db = sqlite3.connect(home / 'state.db')
    db.executescript('CREATE TABLE schema_version(version INTEGER NOT NULL);')
    db.execute('INSERT INTO schema_version VALUES (?)', (version,))
    if sessions_ddl:
        db.executescript(sessions_ddl)
    db.commit()
    db.close()
    return home


class MetadataLeafTests(unittest.TestCase):

    def test_known_versions_open(self):
        for version in sorted(hermes_metadata.KNOWN_METADATA_VERSIONS):
            with tempfile.TemporaryDirectory() as root:
                home = _build(root, version)
                with hermes_metadata.open_readonly(home) as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0], 0)

    def test_unknown_version_is_rejected(self):
        unknown = max(hermes_metadata.KNOWN_METADATA_VERSIONS) + 1
        with tempfile.TemporaryDirectory() as root:
            home = _build(root, unknown)
            with self.assertRaises(ValueError) as ctx:
                with hermes_metadata.open_readonly(home):
                    pass
            self.assertIn('version', str(ctx.exception))

    def test_missing_column_is_rejected(self):
        ddl = _SESSIONS_DDL.replace('    source TEXT,\n', '')
        with tempfile.TemporaryDirectory() as root:
            home = _build(root, max(hermes_metadata.KNOWN_METADATA_VERSIONS), ddl)
            with self.assertRaises(ValueError):
                with hermes_metadata.open_readonly(home):
                    pass

    def test_wrong_column_type_is_rejected(self):
        ddl = _SESSIONS_DDL.replace('ended_at REAL', 'ended_at TEXT')
        with tempfile.TemporaryDirectory() as root:
            home = _build(root, max(hermes_metadata.KNOWN_METADATA_VERSIONS), ddl)
            with self.assertRaises(ValueError):
                with hermes_metadata.open_readonly(home):
                    pass

    def test_missing_sessions_table_is_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            home = _build(root, max(hermes_metadata.KNOWN_METADATA_VERSIONS), sessions_ddl='')
            with self.assertRaises(ValueError):
                with hermes_metadata.open_readonly(home):
                    pass

    def test_connection_is_read_only(self):
        with tempfile.TemporaryDirectory() as root:
            home = _build(root, max(hermes_metadata.KNOWN_METADATA_VERSIONS))
            with self.assertRaises(sqlite3.Error):
                with hermes_metadata.open_readonly(home) as db:
                    db.execute('INSERT INTO sessions(id) VALUES (?)', ('x',))

    def test_production_versions_are_covered(self):
        # 33 is what this machine's gateway actually runs; 32 is the version the
        # assertions were originally written against. Dropping either silently
        # breaks release/continuation on one of them.
        self.assertIn(32, hermes_metadata.KNOWN_METADATA_VERSIONS)
        self.assertIn(33, hermes_metadata.KNOWN_METADATA_VERSIONS)


if __name__ == '__main__':
    unittest.main()
