import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path

MIGRATIONS = Path(__file__).with_name("migrations")
# PRAGMA application_id distinguishes a reader file from a legacy all-in-one DB.
APP_IDS = {"auth": 0x59424155, "reader": 0x59425244}
BASE = {"auth": 1, "reader": 4}
CURRENT = {"auth": 1, "reader": 4}
LEGACY = (2, 3)


class StorageError(RuntimeError):
    def __init__(self, code, reason):
        self.code = code
        super().__init__(reason)


def private_dir(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077:
        raise StorageError(30, "private_directory_required")


def version(conn):
    return conn.execute("PRAGMA user_version").fetchone()[0]


def application_id(conn):
    return conn.execute("PRAGMA application_id").fetchone()[0]


def upgrade(conn, kind, start):
    # Scripts contain plain DDL only. Keep DDL and version updates in one transaction.
    for number in range(start, CURRENT[kind] + 1):
        script = MIGRATIONS / kind / f"{number:03}.sql"
        for statement in script.read_text().split(";"):
            if statement.strip():
                conn.execute(statement)
        conn.execute(f"PRAGMA user_version={number}")


class Database:
    def __init__(self, directory, kind="reader"):
        self.directory = Path(directory).absolute()
        self.kind = kind
        self.path = self.directory / f"{kind}.sqlite3"

    def create(self):
        private_dir(self.directory)
        os.close(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        with closing(self.connect(creating=True)) as conn, conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(f"PRAGMA application_id={APP_IDS[self.kind]}")
            upgrade(conn, self.kind, BASE[self.kind])

    def check(self, conn, *, migrating=False):
        auth = self.kind == "auth"
        if application_id(conn) != APP_IDS[self.kind]:
            raise StorageError(20 if auth else 30, "wrong_database_layout")
        current = version(conn)
        if current != CURRENT[self.kind] and not (
            migrating and BASE[self.kind] <= current < CURRENT[self.kind]
        ):
            if auth:
                raise StorageError(20, "unsupported_auth_schema")
            raise StorageError(10 if current >= BASE["reader"] else 30, "unsupported_reader_schema")

    def connect(self, *, creating=False, snapshot=False, unchecked=False, readonly=False):
        private_dir(self.directory)
        try:
            mode = self.path.lstat().st_mode
        except FileNotFoundError:
            raise StorageError(20 if self.kind == "auth" else 30, f"{self.kind}_missing") from None
        if not stat.S_ISREG(mode):
            raise StorageError(30, "regular_database_required")
        flags = "mode=ro" if readonly or snapshot else "mode=rw"
        if snapshot:
            # A stopped, checkpointed source or SQLite Backup API snapshot only.
            for suffix in ("-wal", "-journal"):
                try:
                    info = self.path.with_name(self.path.name + suffix).lstat()
                except FileNotFoundError:
                    continue
                if info.st_size or not stat.S_ISREG(info.st_mode):
                    raise StorageError(30, "checkpoint_required")
            flags += "&immutable=1"
        conn = sqlite3.connect(f"{self.path.as_uri()}?{flags}", uri=True, timeout=5)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("PRAGMA foreign_keys=ON")
            if not (creating or unchecked):
                self.check(conn)
            return conn
        except BaseException:
            conn.close()
            raise

    @contextmanager
    def read(self, **options):
        with closing(self.connect(**options)) as conn:
            yield conn

    @contextmanager
    def write(self):
        with self.read() as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    def migrate(self, validate):
        with self.read(snapshot=True, unchecked=True) as source:
            self.check(source, migrating=True)
        with self.read(unchecked=True) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self.check(conn, migrating=True)
            upgrade(conn, self.kind, version(conn) + 1)
            validate(conn)


class Problem(Exception):
    def __init__(self, status, code, *, headers=None, data=None):
        super().__init__(code)
        self.status = status
        self.code = code
        self.headers = headers
        self.data = data
