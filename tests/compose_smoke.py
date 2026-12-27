"""Exercise the documented deployment with temporary volumes and a unique Compose project."""

import os
import shutil
import socket
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import httpx
import pyotp
from conftest import PASSWORD, demo_books


def smoke(source, staging):
    project = "reader-test-" + uuid.uuid4().hex[:10]
    for filename in ("compose.yaml", "Dockerfile", "requirements.txt", ".dockerignore"):
        shutil.copyfile(source / filename, staging / filename)
    shutil.copytree(source / "app", staging / "app")
    for name in ("novels", "custom", "data"):
        (staging / name).mkdir(mode=0o700)
    demo_books(staging / "novels")
    password_file = staging / "novels" / ".fixture-password"
    password_file.write_text(PASSWORD)
    password_file.chmod(0o600)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    uid = os.getuid()
    if uid == 0:
        raise RuntimeError("Run the smoke test as a non-root Docker user")
    (staging / ".env").write_text(
        f"PUID={uid}\nPGID={os.getgid()}\nHOST_PORT={port}\nPUBLIC_ORIGIN={origin}\nCOOKIE_SECURE=false\n"
    )
    compose = ["docker", "compose", "-p", project]
    service = "novel-reader"

    def command(*args, capture=False):
        result = subprocess.run([*compose, *args], cwd=staging, check=True, text=True, capture_output=capture)
        return result.stdout.strip() if capture else None

    def run(*args):
        return command("exec", "-T", service, *args, capture=True)

    def post(client, path, csrf, data=None):
        response = client.post("/api/v1/" + path, headers={"origin": origin, "x-csrf-token": csrf}, json=data)
        response.raise_for_status()
        return response.json()

    client = httpx.Client(base_url=origin, timeout=8)
    auth = None
    try:
        command("build", service)
        command("run", "--rm", "--no-deps", service, "python", "-m", "app.cli", "db", "bootstrap",
                "--username", "smoke", "--password-file", "/novels/.fixture-password")
        command("up", "-d", "--wait")
        assert run("cat", "/app/deployment.json") == (source / "app/deployment.json").read_text().strip()
        assert client.get("/readyz").json() == {"ok": True}
        assert run("id", "-u") == str(uid)
        container = command("ps", "-q", service, capture=True)
        inspect = subprocess.check_output(
            [
                "docker",
                "inspect",
                "-f",
                ("{{.HostConfig.ReadonlyRootfs}} {{range .Mounts}}{{.Destination}}:{{.RW}} {{end}}"),
                container,
            ],
            text=True,
        )
        assert inspect.startswith("true ") and "/novels:false" in inspect and "/custom:false" in inspect
        assert "/data:true" in inspect
        assert client.get("/api/v1/novels").status_code == 401
        nonce = client.get("/api/v1/auth/nonce").json()["csrf"]
        auth = post(client, "auth/login", nonce, {"username": "smoke", "password": PASSWORD})
        enrollment = post(client, "auth/totp/enroll/start", auth["csrf"])
        auth = post(
            client, "auth/totp/enroll/confirm", auth["csrf"], {"code": pyotp.TOTP(enrollment["secret"]).now()}
        )
        bookshelf = client.get("/api/v1/novels").json()["items"]
        novel = next(item for item in bookshelf if item["chapter_count"] > 1)
        chapter = client.get(f"/api/v1/novels/{novel['id']}/chapters").json()["items"][0]["id"]
        info = client.get(f"/api/v1/chapters/{chapter}").json()
        put = client.put(
            f"/api/v1/progress/{chapter}",
            headers={"origin": origin, "x-csrf-token": auth["csrf"]},
            json={
                "content_version": info["content_version"],
                "offset_utf16": 6,
                "expected_chapter_revision": 0,
                "expected_novel_revision": 0,
            },
        )
        put.raise_for_status()
        assert put.json()["offset_utf16"] == 6
        pref = client.get("/api/v1/settings").json()
        pref["settings"]["font_size"] = 23
        client.put(
            "/api/v1/settings",
            headers={"origin": origin, "x-csrf-token": auth["csrf"]},
            json={"settings": pref["settings"], "expected_revision": pref["revision"]},
        ).raise_for_status()
        print(
            run(
                "python",
                "-c",
                "from pathlib import Path\n"
                "for p in Path('/proc').glob('[0-9]*/cmdline'):\n"
                " if p.read_bytes().startswith(b'python\\x00-m\\x00app\\x00'):\n"
                "  print(p.parent.joinpath('status').read_text().split('VmRSS:')[1].splitlines()[0].strip())",
            ),
            "idle server VmRSS",
            flush=True,
        )
        container_id = command("ps", "-q", service, capture=True)
        image = subprocess.check_output(
            ["docker", "inspect", "-f", "{{.Image}}", container_id], text=True
        ).strip()
        print(
            subprocess.check_output(
                ["docker", "image", "inspect", "-f", "{{.Architecture}} {{.Size}} bytes", image], text=True
            ).strip(),
            flush=True,
        )
        command("stop")
        shutil.copytree(staging / "data", staging / "backup")
        (staging / "data").rename(staging / "original-data")
        shutil.copytree(staging / "backup", staging / "data")
        command("up", "-d", "--force-recreate", "--wait")
        assert client.get("/api/v1/me").json()["username"] == "smoke"
        assert client.get(f"/api/v1/progress/{chapter}").json()["offset_utf16"] == 6
        assert client.get("/api/v1/settings").json()["settings"]["font_size"] == 23
        post(client, "auth/logout", auth["csrf"])
        nonce = client.get("/api/v1/auth/nonce").json()["csrf"]
        auth = post(client, "auth/login", nonce, {"username": "smoke", "password": PASSWORD})
        assert auth["stage"] == "verify"
        future_code = pyotp.TOTP(enrollment["secret"]).at(int(time.time()) + 30)
        assert (
            post(client, "auth/totp/verify", auth["csrf"], {"code": future_code})["stage"] == "authenticated"
        )
        assert client.get(f"/api/v1/progress/{chapter}").json()["offset_utf16"] == 6
        print("Compose smoke passed", flush=True)
    except BaseException:
        subprocess.run([*compose, "logs", "--tail", "40"], cwd=staging, check=False)
        raise
    finally:
        client.close()
        subprocess.run([*compose, "down"], cwd=staging, check=False)


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="novel-reader-compose-", dir="/tmp") as directory:
        smoke(root, Path(directory))
