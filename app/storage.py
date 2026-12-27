"""Offline database administration and runtime validation. Never activate a candidate here."""

import hashlib
import os
import secrets
import sqlite3
from contextlib import closing, contextmanager
from functools import lru_cache
from itertools import zip_longest
from pathlib import Path

import pyotp
from argon2 import extract_parameters
from cryptography.exceptions import InvalidTag

from .auth import Factors, create_user, normalize, read_key
from .db import (
    APP_IDS,
    BASE,
    CURRENT,
    LEGACY,
    Database,
    StorageError,
    application_id,
    private_dir,
    upgrade,
    version,
)
from .library import Library

AUTH_TABLES = ("users", "recovery", "rates", "sessions", "challenges")
READER_TABLES = ("novels", "chapters", "progress", "resume", "settings", "scans", "novel_reading_epochs")
SHELF_TABLES = ("shelf_state", "bookmarks")
MARKER = ".yeobaek-incomplete"


def ensure_complete(directory):
    private_dir(directory)
    if os.path.lexists(directory / MARKER):
        raise StorageError(30, "incomplete_candidate")


@contextmanager
def candidate(config, folder, source=None):
    folder = Path(folder).absolute()
    private_dir(folder)
    for other in (source, config.library, config.custom):
        if other is None:
            continue
        a, b = folder.resolve(), other.resolve()
        if a == b or a in b.parents or b in a.parents:
            raise StorageError(30, "overlapping_paths")
    if any(folder.iterdir()):
        raise StorageError(30, "empty_output_required")
    marker = folder / MARKER
    marker.touch(mode=0o600, exist_ok=False)
    yield folder
    marker.unlink()


def load_key(directory):
    try:
        return read_key(directory)
    except (FileNotFoundError, RuntimeError):
        raise StorageError(21, "invalid_or_missing_key") from None


def init_auth(directory, key):
    with (directory / "auth.key").open("xb") as out:
        os.fchmod(out.fileno(), 0o600)
        out.write(key)
        out.flush()
        os.fsync(out.fileno())
    db = Database(directory, "auth")
    db.create()
    with db.write() as conn:
        conn.execute("INSERT INTO key_binding VALUES(1,?)", (hashlib.sha256(key).digest(),))
    return db


def schema(conn):
    return dict(
        conn.execute("SELECT name,sql FROM sqlite_schema WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'")
    )


@lru_cache
def expected(kind):
    with closing(sqlite3.connect(":memory:")) as conn:
        upgrade(conn, kind, BASE[kind])
        return schema(conn)


def integrity(conn, code):
    if (
        conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
        or conn.execute("PRAGMA foreign_key_check").fetchone()
    ):
        raise StorageError(code, "integrity_failed")


def validate_auth(conn, key, *, legacy=False, full=True):
    if not legacy:
        if schema(conn) != expected("auth"):
            raise StorageError(20, "invalid_auth_schema")
        row = conn.execute("SELECT fingerprint FROM key_binding WHERE singleton=1").fetchone()
        if row is None or row[0] != hashlib.sha256(key).digest():
            raise StorageError(21, "key_mismatch")
    if not conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        raise StorageError(22, "empty_auth")
    if not full:
        return
    if not legacy:
        integrity(conn, 20)
    factors = Factors(key)
    for user in conn.execute("SELECT id,name,display,password,enabled,role,last_step,must_enroll FROM users"):
        try:
            if (
                not user["id"]
                or normalize(user["display"]) != user["name"]
                or user["role"] not in ("admin", "reader")
                or user["enabled"] not in (0, 1)
                or user["must_enroll"] not in (0, 1)
                or not isinstance(user["last_step"], int)
            ):
                raise ValueError
            extract_parameters(user["password"])
        except (TypeError, ValueError, AttributeError):
            raise StorageError(22, "invalid_account") from None
    for uid, blob in conn.execute(
        "SELECT id,secret FROM users WHERE secret IS NOT NULL UNION ALL "
        "SELECT user_id,pending FROM challenges WHERE pending IS NOT NULL"
    ):
        try:
            secret = factors.decrypt(blob, uid)
            if not pyotp.TOTP(secret).byte_secret():
                raise ValueError
        except (InvalidTag, RuntimeError, IndexError, TypeError, ValueError, AttributeError):
            raise StorageError(21, "factor_verification_failed") from None


def validate_reader(conn, *, full=True):
    if schema(conn) != expected("reader"):
        raise StorageError(30, "invalid_reader_schema")
    if not full:
        return None
    integrity(conn, 30)
    return conn.execute("SELECT count(*) FROM chapters WHERE available").fetchone()[0]


@contextmanager
def auth_errors():
    try:
        yield
    except sqlite3.DatabaseError as exc:
        if getattr(exc, "sqlite_errorcode", 0) & 255 in (
            sqlite3.SQLITE_CORRUPT,
            sqlite3.SQLITE_NOTADB,
            sqlite3.SQLITE_ERROR,
            sqlite3.SQLITE_SCHEMA,
        ):
            raise StorageError(20, "invalid_auth_database") from None
        raise


def verify_auth(directory, *, snapshot=False, full=True):
    ensure_complete(directory)
    with auth_errors(), Database(directory, "auth").read(snapshot=snapshot, readonly=True) as conn:
        key = load_key(directory)
        validate_auth(conn, key, full=full)
        return key


def verify_reader(directory, *, snapshot=False, full=True):
    ensure_complete(directory)
    with Database(directory).read(snapshot=snapshot, readonly=True) as conn:
        return validate_reader(conn, full=full)


def bootstrap(config, name, password):
    with candidate(config, config.data) as folder:
        key = secrets.token_bytes(64)
        auth = init_auth(folder, key)
        create_user(auth, name, password, "admin", fresh_only=True)
        with auth.read() as conn:
            validate_auth(conn, key)
        Database(folder).create()


@contextmanager
def legacy_source(source):
    ensure_complete(source)
    if os.path.lexists(source / "auth.sqlite3"):
        raise StorageError(30, "legacy_source_required")
    with Database(source).read(snapshot=True, unchecked=True) as conn:
        if application_id(conn) != 0 or version(conn) not in LEGACY:
            raise StorageError(30, "unsupported_legacy_schema")
        key = load_key(source)
        with auth_errors():
            validate_auth(conn, key, legacy=True)
        yield conn, key


def copy_table(src, dest, table):
    # Columns come only from the newly created schema, never from the source.
    columns = [r[1] for r in dest.execute(f"PRAGMA table_info({table})")]
    names = ",".join(columns)
    placeholders = ",".join("?" for _ in columns)
    dest.executemany(
        f"INSERT INTO {table} VALUES({placeholders})", src.execute(f"SELECT {names} FROM {table}")
    )


def compare_auth(src, key, folder):
    if load_key(folder) != key:
        raise StorageError(21, "key_mismatch")
    with auth_errors(), Database(folder, "auth").read(snapshot=True) as dest:
        validate_auth(dest, key)
        for table in AUTH_TABLES:
            columns = ",".join(r[1] for r in dest.execute(f"PRAGMA table_info({table})"))
            sql = f"SELECT {columns} FROM {table} ORDER BY {columns}"
            if any(a != b for a, b in zip_longest(src.execute(sql), dest.execute(sql))):
                raise StorageError(22, "auth_preservation_failed")


def split(config, source, output, rebuilt=None):
    with legacy_source(source) as (src, key), candidate(config, output, source) as folder:
        auth = init_auth(folder, key)
        with auth_errors(), auth.write() as dest:
            for table in AUTH_TABLES:
                copy_table(src, dest, table)
        compare_auth(src, key, folder)
        reader = Database(folder)
        reader.create()
        with reader.write() as dest:
            if rebuilt is None:
                for table in READER_TABLES + (SHELF_TABLES if version(src) == 3 else ()):
                    copy_table(src, dest, table)
                dest.executemany(
                    "INSERT INTO reading_epochs VALUES(?,?)",
                    src.execute("SELECT id,reading_epoch FROM users"),
                )
            else:
                ensure_complete(rebuilt)
                with Database(rebuilt).read(snapshot=True) as fresh:
                    if not validate_reader(fresh):
                        raise StorageError(11, "empty_rebuild")
                    for table in ("novels", "chapters", "scans"):
                        copy_table(fresh, dest, table)
            validate_reader(dest)


def verify_split(source, output):
    ensure_complete(output)
    with legacy_source(source) as (src, key):
        compare_auth(src, key, output)
    return verify_reader(output, snapshot=True)


def rebuild(config, output):
    with candidate(config, output, config.data) as folder:
        reader = Database(folder)
        reader.create()
        if not config.library.is_dir() or config.library.is_symlink():
            raise StorageError(30, "library_unavailable")
        library = Library(config, reader)
        if library.scan() != "ok":
            raise StorageError(30, "scan_failed")
        with reader.read() as conn:
            count = validate_reader(conn)
            if not count:
                raise StorageError(11, "empty_library")
            return count


def inspect(directory):
    ensure_complete(directory)
    if not os.path.lexists(directory / "auth.sqlite3"):
        with Database(directory).read(snapshot=True, unchecked=True) as conn:
            if application_id(conn) == 0 and version(conn) in LEGACY and "users" in schema(conn):
                return {"layout": "legacy", "legacy_schema": version(conn)}
        raise StorageError(20, "auth_missing")
    result = {"layout": "split"}
    for kind in CURRENT:
        with Database(directory, kind).read(snapshot=True, unchecked=True) as conn:
            if application_id(conn) != APP_IDS[kind]:
                raise StorageError(20 if kind == "auth" else 30, "wrong_database_layout")
            result[kind + "_schema"] = version(conn)
    return result
