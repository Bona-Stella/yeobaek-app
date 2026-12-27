"""Offline rehearsal using two locally built images and disposable synthetic data."""

import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

START = """
import asyncio, sys
from pathlib import Path
from app.main import create_app
from app.auth import hasher

async def check():
    app = create_app()
    async with app.router.lifespan_context(app):
        with app.state.auth.db.read() as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == int(sys.argv[1])
            row = conn.execute("SELECT password FROM users WHERE role='admin' AND enabled=1").fetchone()
            assert hasher.verify(row[0], Path("/fixture/password").read_text())

asyncio.run(check())
"""


def rehearse(root, old, new):
    fixture = root / "fixture"
    legacy = root / "legacy"
    candidate = root / "candidate"
    backup = root / "backup"
    restored = root / "restored"
    for path in (fixture, legacy, candidate):
        path.mkdir(mode=0o700)
    password = fixture / "password"
    password.write_text(secrets.token_urlsafe(32))
    password.chmod(0o600)

    def run(image, mounts, *args):
        command = [
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--user",
            f"{os.getuid()}:{os.getgid()}",
            "-e",
            "SCAN_ON_STARTUP=false",
            "-e",
            "WATCH_LIBRARY=false",
            "-v",
            f"{fixture}:/fixture:ro",
        ]
        for path, dest in mounts.items():
            command.extend(["-v", f"{path}:{dest}"])
        subprocess.run([*command, image, "python", *args], check=True)

    run(
        old,
        {legacy: "/data"},
        "-m",
        "app.cli",
        "users",
        "create",
        "--role",
        "admin",
        "--username",
        "fixture-user",
        "--password-file",
        "/fixture/password",
    )
    run(old, {legacy: "/data"}, "-c", START, "2")
    shutil.copytree(legacy, backup)
    for action, mode in (("split-legacy", "rw"), ("verify-split", "ro")):
        run(
            new,
            {legacy: "/legacy:ro", candidate: f"/candidate:{mode}"},
            "-m",
            "app.cli",
            "db",
            action,
            "--source",
            "/legacy",
            "--output",
            "/candidate",
        )
    run(new, {candidate: "/data"}, "-c", START, "1")
    for path in backup.iterdir():
        assert path.read_bytes() == (legacy / path.name).read_bytes()
    shutil.copytree(backup, restored)
    run(old, {restored: "/data"}, "-c", START, "2")
    assert (restored / "auth.key").read_bytes() == (candidate / "auth.key").read_bytes()
    print("Legacy startup, split startup and legacy restore passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        rehearse(Path(folder), *sys.argv[1:])
