import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


class Database:
    def __init__(self, directory):
        self.directory = directory
        self.path = directory / "reader.sqlite3"

    def connect(self):
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @contextmanager
    def read(self):
        with closing(self.connect()) as conn:
            yield conn

    @contextmanager
    def write(self):
        with self.read() as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    def migrate(self):
        os.umask(0o077)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.directory.is_symlink() or self.directory.stat().st_mode & 0o077:
            raise RuntimeError("Data directory must be private (0700)")
        scripts = sorted(Path(__file__).with_name("migrations").glob("*.sql"))
        with self.read() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("BEGIN IMMEDIATE")
            try:
                current = conn.execute("PRAGMA user_version").fetchone()[0]
                if current > len(scripts):
                    raise RuntimeError("Database schema is newer than this application")
                for index, script in enumerate(scripts, 1):
                    if index > current:
                        for statement in script.read_text().split(";"):
                            if statement.strip():
                                conn.execute(statement)
                        conn.execute(f"PRAGMA user_version = {index}")
                conn.commit()
            except BaseException:
                conn.rollback()
                raise


class Problem(Exception):
    def __init__(self, status, code, *, headers=None, data=None):
        super().__init__(code)
        self.status = status
        self.code = code
        self.headers = headers
        self.data = data
