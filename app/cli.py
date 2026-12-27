import argparse
import getpass
import json
import os
import sqlite3
import stat
import sys
from pathlib import Path

from . import storage
from .auth import clear_access, create_user, hasher, issue_recovery, normalize, password_valid
from .config import Config
from .db import CURRENT, Database, StorageError


def read_password(args):
    if args.password_file:
        fd = os.open(args.password_file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            if (
                not stat.S_ISREG(os.fstat(source.fileno()).st_mode)
                or os.fstat(source.fileno()).st_mode & 0o007
            ):
                raise ValueError("Use a private password file")
            result = source.read(1027).decode().removesuffix("\n").removesuffix("\r")
    else:
        result = getpass.getpass("Password: ")
        if result != getpass.getpass("Confirm password: "):
            raise ValueError("Passwords do not match")
    if not password_valid(result, 15):
        raise ValueError("Password must be 15–256 characters and at most 1024 UTF-8 bytes")
    return result


def db_command(args):
    config = Config()
    directory = config.data
    action = args.action
    if action == "inspect":
        return storage.inspect(directory)
    if action == "bootstrap":
        storage.bootstrap(config, args.username, read_password(args))
    if action == "rebuild-reader":
        count = storage.rebuild(config, args.output)
        return reader_result(count)
    if action in ("split-legacy", "verify-split"):
        if action == "split-legacy":
            storage.split(config, args.source, args.output, args.rebuilt_reader)
        count = storage.verify_split(args.source, args.output)
        return {**reader_result(count), "auth_valid": True, "auth_schema": CURRENT["auth"]}
    storage.ensure_complete(directory)
    if action == "migrate-reader":
        Database(directory).migrate(storage.validate_reader)
    if action == "migrate-auth":
        key = storage.load_key(directory)
        with storage.auth_errors():
            Database(directory, "auth").migrate(lambda conn: storage.validate_auth(conn, key))
    result = {"layout": "split"}
    if action in ("verify-auth", "migrate-auth", "bootstrap"):
        storage.verify_auth(directory, snapshot=True)
        result.update(auth_schema=CURRENT["auth"], auth_valid=True)
    if action in ("verify-reader", "migrate-reader", "bootstrap"):
        result.update(reader_result(storage.verify_reader(directory, snapshot=True)))
    return result


def reader_result(count):
    return {
        "layout": "split",
        "reader_schema": CURRENT["reader"],
        "reader_valid": True,
        "chapters": count,
        "reindex_required": not count,
    }


class DBParser(argparse.ArgumentParser):
    def error(self, message):
        raise StorageError(30, "invalid_arguments")


def db_main():
    parser = DBParser(prog="python -m app.cli db", allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in (
        "inspect",
        "verify-auth",
        "verify-reader",
        "migrate-auth",
        "migrate-reader",
        "rebuild-reader",
        "split-legacy",
        "verify-split",
        "bootstrap",
    ):
        cmd = commands.add_parser(action, allow_abbrev=False)
        if action in ("split-legacy", "verify-split"):
            cmd.add_argument("--source", type=Path, required=True)
        if action in ("split-legacy", "verify-split", "rebuild-reader"):
            cmd.add_argument("--output", type=Path, required=True)
        if action == "split-legacy":
            cmd.add_argument("--rebuilt-reader", type=Path)
        if action == "bootstrap":
            cmd.add_argument("--username", required=True)
            cmd.add_argument("--password-file", type=Path)
    try:
        result = db_command(parser.parse_args(sys.argv[2:]))
    except StorageError as error:
        code, reason = error.code, str(error)
    except (OSError, sqlite3.Error, ValueError, EOFError):
        code, reason = 30, "storage_or_environment_error"
    except Exception:  # noqa: BLE001 - never expose raw exceptions on the CLI
        code, reason = 1, "unexpected_failure"
    else:
        print(json.dumps({"ok": True, **result}))
        return
    print(json.dumps({"ok": False, "code": code, "error": reason}))
    raise SystemExit(code)


def main():
    os.umask(0o077)
    if sys.argv[1:2] == ["db"]:
        return db_main()
    parser = argparse.ArgumentParser(description="Novel Reader administration")
    groups = parser.add_subparsers(dest="group", required=True)
    commands = groups.add_parser("users").add_subparsers(dest="action", required=True)
    for action in (
        "create",
        "enable",
        "disable",
        "password",
        "reset-totp",
        "revoke-sessions",
        "reissue-recovery",
    ):
        command = commands.add_parser(action)
        command.add_argument("--username", required=True)
        if action in ("create", "password"):
            command.add_argument("--password-file", type=Path)
        if action == "create":
            command.add_argument("--role", choices=("admin", "reader"), default="reader")
    args = parser.parse_args()
    db = Database(Config().data, "auth")
    storage.verify_auth(db.directory)
    try:
        if args.action == "create":
            create_user(db, args.username, read_password(args), args.role)
            return
        encoded = hasher.hash(read_password(args)) if args.action == "password" else None
        with db.write() as conn:
            row = conn.execute(
                "SELECT id,secret FROM users WHERE name=?", (normalize(args.username),)
            ).fetchone()
            if not row:
                raise ValueError("User does not exist")
            user_id = row["id"]
            if encoded:
                conn.execute("UPDATE users SET password=? WHERE id=?", (encoded, user_id))
            if args.action in ("enable", "disable"):
                conn.execute("UPDATE users SET enabled=? WHERE id=?", (args.action == "enable", user_id))
            clear_access(conn, user_id, reset_factor=args.action == "reset-totp")
            codes = []
            if args.action == "reissue-recovery":
                if not row["secret"]:
                    raise ValueError("TOTP enrollment is required")
                codes = issue_recovery(conn, user_id)
        if codes:
            print("\n".join(codes))
    except sqlite3.IntegrityError:
        parser.exit(2, "Account already exists.\n")
    except (ValueError, OSError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()
