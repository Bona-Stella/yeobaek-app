import argparse
import getpass
import os
import sqlite3
from pathlib import Path

from .auth import clear_access, create_user, hasher, issue_recovery, normalize, password_valid
from .config import Config
from .db import Database


def read_password(args):
    if args.password_file:
        fd = os.open(args.password_file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            if os.fstat(source.fileno()).st_mode & 0o007:
                raise ValueError("Use a private password file")
            result = source.read(1027).decode().removesuffix("\n").removesuffix("\r")
    else:
        result = getpass.getpass("Password: ")
        if result != getpass.getpass("Confirm password: "):
            raise ValueError("Passwords do not match")
    if not password_valid(result, 15):
        raise ValueError("Password must be 15–256 characters and at most 1024 UTF-8 bytes")
    return result


def main():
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
    db = Database(Config().data)
    db.migrate()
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
