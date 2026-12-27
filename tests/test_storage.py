import errno
import json
import os
import shutil
import sqlite3
import sys
import tomllib
from contextlib import closing
from pathlib import Path

import pyotp
import pytest
from conftest import PASSWORD, demo_books
from fastapi.testclient import TestClient
from test_api import ORIGIN, headers, login

from app import cli, storage
from app.auth import Factors, digest, hasher
from app.config import Config
from app.db import BASE, CURRENT, LEGACY, MIGRATIONS, Database, StorageError
from app.main import create_app


def empty(path):
    path.mkdir(mode=0o700)
    return path


def snapshot(path):
    return {p.name: p.read_bytes() for p in path.iterdir() if p.is_file()}


@pytest.fixture
def command(monkeypatch, capsys, paths):
    for name, value in paths.items():
        monkeypatch.setenv(name, value)

    def run(*args, code=0):
        monkeypatch.setattr(sys, "argv", ["app.cli", "db", *map(str, args)])
        if code:
            with pytest.raises(SystemExit) as exc:
                cli.main()
            assert exc.value.code == code
        else:
            cli.main()
        captured = capsys.readouterr()
        assert captured.err == ""
        assert PASSWORD not in captured.out and "fixture-user" not in captured.out
        result = json.loads(captured.out)
        assert result["ok"] == (not code)
        if code:
            assert result["code"] == code
        return result

    return run


def legacy(folder, number, now):
    empty(folder)
    key = os.urandom(64)
    (folder / "auth.key").write_bytes(key)
    (folder / "auth.key").chmod(0o600)
    secret = pyotp.random_base32()
    with closing(sqlite3.connect(folder / "reader.sqlite3")) as conn, conn:
        for i in range(1, number + 1):
            conn.executescript((MIGRATIONS / f"{i:03}.sql").read_text())
        conn.execute(f"PRAGMA user_version = {number}")
        encoded = hasher.hash(PASSWORD)
        conn.execute(
            "INSERT INTO users(id,name,display,password,role,created_at,secret,last_step,reading_epoch)"
            " VALUES('u','fixture-user','Fixture-User',?,'admin',1,?,?,8)",
            (encoded, Factors(key).encrypt(secret, "u"), now // 30),
        )
        conn.execute(
            "INSERT INTO users(id,name,display,password,role,created_at,enabled,must_enroll)"
            " VALUES('d','disabled','disabled',?,'reader',1,0,1)",
            (encoded,),
        )
        conn.execute("INSERT INTO recovery VALUES('u',?)", (digest("a" * 32),))
        conn.execute("INSERT INTO rates VALUES('login','target',123,2)")
        conn.execute("INSERT INTO novels VALUES('n','book','Book','{}',NULL,1)")
        conn.execute("INSERT INTO chapters VALUES('c','n','book/a.txt','a',1,0,10,1,1,NULL)")
        conn.execute("INSERT INTO resume VALUES('u','n','c',5,1)")
        conn.execute(
            "INSERT INTO progress(user_id,chapter_id,offset_utf16,revision,updated_at) VALUES('u','c',42,5,1)"
        )
        conn.execute("INSERT INTO settings VALUES('u','{}',2,3)")
        if number == 3:
            conn.execute("INSERT INTO shelf_state VALUES('u','n',1,0,NULL)")
            conn.execute("INSERT INTO bookmarks VALUES('b','u','c','v',42,30,1)")
    return secret, encoded


@pytest.mark.parametrize("number", LEGACY)
def test_upgrade_preserves_existing_reading_data(config, command, tmp_path, number, auth_clock):
    src = tmp_path / "legacy"
    secret, encoded = legacy(src, number, auth_clock.now)
    before = snapshot(src)
    target = empty(config.data)
    args = ("--source", src, "--output", target)
    assert command("split-legacy", *args)["chapters"] == 1
    command("verify-split", *args)
    command("split-legacy", *args, code=30)
    assert snapshot(src) == before
    assert (target / "auth.key").read_bytes() == before["auth.key"]
    assert command("inspect") == {"ok": True, "layout": "split", "reader_schema": 4, "auth_schema": 1}
    original = snapshot(target)
    command("verify-auth")
    command("verify-reader")
    assert snapshot(target) == original
    command("migrate-reader")
    command("migrate-reader")
    assert (target / "auth.sqlite3").read_bytes() == original["auth.sqlite3"]
    command("migrate-auth")
    command("verify-split", *args)
    assert encoded.encode() not in (target / "reader.sqlite3").read_bytes()
    with Database(target).read() as conn:
        assert "users" not in storage.schema(conn)
        assert conn.execute("SELECT chapter_id FROM resume").fetchone()[0] == "c"
        assert conn.execute("SELECT offset_utf16 FROM progress").fetchone()[0] == 42
        assert conn.execute("SELECT reading_epoch FROM reading_epochs WHERE id='u'").fetchone()[0] == 8
        assert conn.execute("SELECT count(*) FROM bookmarks").fetchone()[0] == number - 2
        assert conn.execute("SELECT count(*) FROM shelf_state").fetchone()[0] == number - 2
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    with Database(target, "auth").read() as conn:
        assert "novels" not in storage.schema(conn)
        assert conn.execute("SELECT password FROM users WHERE id='u'").fetchone()[0] == encoded
    with TestClient(create_app(config), base_url=ORIGIN) as client:
        assert login(client, "disabled").status_code == 401
        challenge = login(client, "fixture-user").json()
        assert challenge["stage"] == "verify"
        otp = pyotp.TOTP(secret)
        for step, expected in ((0, 401), (30, 200)):
            response = client.post(
                "/api/v1/auth/totp/verify",
                headers=headers(challenge),
                json={"code": otp.at(auth_clock.now + step)},
            )
            assert response.status_code == expected
        assert client.get("/api/v1/me").json()["role"] == "admin"
        challenge = login(client, "fixture-user", recovery=True).json()
        for char, expected in (("b", 401), ("a", 200)):
            response = client.post(
                "/api/v1/auth/recovery/verify", headers=headers(challenge), json={"code": char * 32}
            )
            assert response.status_code == expected
    command("verify-split", *args, code=22)
    assert snapshot(src) == before


@pytest.fixture
def installed(config, tmp_path, command):
    empty(config.data)
    password = tmp_path / "password"
    password.write_text(PASSWORD)
    password.chmod(0o600)
    args = ("bootstrap", "--username", "fixture-user", "--password-file", password)
    command(*args)
    command(*args, code=30)
    return config.data


@pytest.mark.parametrize(
    ("issue", "code"),
    [
        ("missing", 20),
        ("corrupt", 20),
        ("empty", 22),
        ("no_key", 21),
        ("wrong_key", 21),
        ("new_auth", 20),
        ("new_reader", 10),
        ("lost_reader", 30),
        ("incomplete", 30),
    ],
)
def test_fail_closed(issue, code, installed, config, command):
    auth = installed / "auth.sqlite3"
    key = installed / "auth.key"
    if issue == "missing":
        auth.unlink()
    if issue == "corrupt":
        auth.write_bytes(b"corrupt")
    if issue == "empty":
        with Database(installed, "auth").write() as conn:
            conn.execute("DELETE FROM users")
    if issue == "no_key":
        key.unlink()
    if issue == "wrong_key":
        key.write_bytes(os.urandom(64))
    if issue.startswith("new_"):
        with Database(installed, issue[4:]).write() as conn:
            conn.execute("PRAGMA user_version=99")
    if issue == "lost_reader":
        (installed / "reader.sqlite3").unlink()
    if issue == "incomplete":
        (installed / storage.MARKER).touch()
    before = snapshot(installed)
    command("verify-reader" if issue.endswith("reader") else "verify-auth", code=code)
    with pytest.raises(StorageError) as exc, TestClient(create_app(config)):
        pytest.fail("unexpected startup")
    assert exc.value.code == code
    # A normal SQLite read can create shared memory and an empty WAL.
    after = snapshot(installed)
    for name in set(after) - set(before):
        assert name.endswith(".sqlite3-shm") or (name.endswith(".sqlite3-wal") and not after[name])
        del after[name]
    assert after == before


def test_rebuild_and_login(config, installed, tmp_path, command):
    target = empty(tmp_path / "new")
    command("rebuild-reader", "--output", target, code=11)
    command("rebuild-reader", "--output", target, code=30)
    demo_books(config.library)
    (config.library / "달빛 도서관/metadata.json").write_text('{"author":"example"}')
    (config.library / "달빛 도서관/cover.jpg").write_bytes(b"fixture")
    (config.custom / "custom.css").write_text("body {}")

    def originals():
        return {
            p: p.read_bytes()
            for root in (config.library, config.custom)
            for p in root.rglob("*")
            if p.is_file()
        }

    before, files = snapshot(installed), originals()
    rebuilt = empty(tmp_path / "rebuilt")
    result = command("rebuild-reader", "--output", rebuilt)
    assert result["chapters"] == 15 and not result["reindex_required"]
    assert snapshot(installed) == before and originals() == files
    assert list(snapshot(rebuilt)) == ["reader.sqlite3"]
    (installed / "reader.sqlite3").rename(tmp_path / "previous")
    shutil.copyfile(rebuilt / "reader.sqlite3", installed / "reader.sqlite3")
    local = Config(
        {
            "PUBLIC_ORIGIN": ORIGIN,
            "DATA_PATH": str(installed),
            "LIBRARY_PATH": str(config.library),
            "CUSTOM_PATH": str(config.custom),
            "SCAN_ON_STARTUP": "false",
            "WATCH_LIBRARY": "false",
            "TOTP_REQUIRED": "false",
        }
    )
    with TestClient(create_app(local), base_url=ORIGIN) as client:
        assert login(client, "fixture-user").status_code == 200
        assert len(client.get("/api/v1/novels").json()["items"]) == 2
        assert client.get("/readyz").status_code == 200
        (installed / "auth.key").unlink()
        assert client.get("/readyz").status_code == 503


@pytest.mark.parametrize("error", [errno.ENOSPC, errno.EACCES, errno.EIO])
def test_storage_errors_never_request_reset(installed, command, monkeypatch, error):
    before = snapshot(installed)

    def fail(*args, **kwargs):
        raise OSError(error, "sensitive-message")

    monkeypatch.setattr(Database, "connect", fail)
    assert command("migrate-reader", code=30)["error"] == "storage_or_environment_error"
    assert snapshot(installed) == before


def test_deployment_contract():
    manifest = json.loads(Path("app/deployment.json").read_text())
    assert manifest["version"] == tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
    assert manifest["contract_version"] == 1 and manifest["application"] == "yeobaek"
    assert manifest["database_layout"] == "split"
    assert manifest["legacy"] == {"split_supported": True, "supported_schemas": list(LEGACY)}
    for kind, current in CURRENT.items():
        assert manifest[kind]["schema"] == current
        assert manifest[kind]["readable_schemas"] == [current]
        versions = list(range(BASE[kind], current + 1))
        assert manifest[kind]["migratable_from"] == versions
        assert sorted(int(p.stem) for p in (MIGRATIONS / kind).glob("*.sql")) == versions
    assert manifest["auth"]["reset_allowed"] is False
    assert manifest["reader"]["reset_supported"] is True


def test_interrupted_split(config, tmp_path, command, auth_clock, monkeypatch):
    src = tmp_path / "legacy"
    legacy(src, 2, auth_clock.now)
    before = snapshot(src)
    out = empty(tmp_path / "partial")

    def fail(*args):
        raise OSError(errno.ENOSPC, "no space")

    with monkeypatch.context() as patched:
        patched.setattr(storage, "validate_reader", fail)
        command("split-legacy", "--source", src, "--output", out, code=30)
    assert (out / storage.MARKER).exists()
    command("verify-split", "--source", src, "--output", out, code=30)
    command("split-legacy", "--source", src, "--output", out, code=30)
    demo_books(config.library)
    rebuilt = empty(tmp_path / "index")
    command("rebuild-reader", "--output", rebuilt)
    result = command(
        "split-legacy", "--source", src, "--output", empty(config.data), "--rebuilt-reader", rebuilt
    )
    assert result["chapters"] == 15 and snapshot(src) == before
    command("verify-auth")


def test_missing_mount_and_bad_arguments(command, config, tmp_path):
    config.library.rename(tmp_path / "unmounted")
    command("rebuild-reader", "--output", empty(tmp_path / "out"), code=30)
    command("inspect", PASSWORD, code=30)
