import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from http.cookies import SimpleCookie

import pyotp
import pytest
from conftest import PASSWORD, demo_books
from fastapi.testclient import TestClient

from app.auth import clear_access, create_user
from app.config import Config
from app.db import Problem
from app.main import create_app

ORIGIN = "https://reader.test"


def login(client, username="reader", recovery=False, password=PASSWORD):
    nonce = client.get("/api/v1/auth/nonce").json()
    return client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password, "recovery": recovery},
        headers=headers(nonce),
    )


def headers(state):
    return {"origin": ORIGIN, "X-CSRF-Token": state["csrf"]}


def enroll(client, challenge, now=None):
    auth = headers(challenge.json())
    setup = client.post("/api/v1/auth/totp/enroll/start", headers=auth)
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    otp = pyotp.TOTP(secret)
    wrong = next(
        str(n).zfill(6) for n in range(100) if not otp.verify(str(n).zfill(6), for_time=now, valid_window=1)
    )
    assert (
        client.post("/api/v1/auth/totp/enroll/confirm", headers=auth, json={"code": wrong}).status_code == 401
    )
    verified = client.post(
        "/api/v1/auth/totp/enroll/confirm",
        headers=auth,
        json={"code": otp.now() if now is None else otp.at(now)},
    )
    assert verified.status_code == 200, verified.text
    assert len(verified.json()["recovery_codes"]) == 10
    return verified.json(), secret


def make_session(app, username="reader", role="reader", now=None):
    create_user(app.state.db, username, PASSWORD, role)
    client = TestClient(app, base_url=ORIGIN)
    state, secret = enroll(client, login(client, username), now)
    return client, state, secret


def test_auth_roles_cookies_recovery_and_session_revocation(config):
    app = create_app(config)
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/readyz").status_code == 200
        assert client.get("/api/v1/novels").status_code == 401
        assert client.get("/api/v1/custom/custom.css").status_code == 401
        assert client.get("/", follow_redirects=False).headers["location"] == "/login"
        assert client.get("/settings", follow_redirects=False).headers["location"] == "/login?next=/settings"
        assert (
            client.post("/api/v1/auth/login", json={"username": "reader", "password": PASSWORD}).status_code
            == 403
        )
        assert login(client).json()["error"] == "invalid_credentials"
        create_user(app.state.db, "reader", PASSWORD, "reader")
        challenge = login(client)
        assert challenge.json()["stage"] == "enroll"
        flags = [
            value for value in challenge.headers.get_list("set-cookie") if "__Host-nr_challenge=" in value
        ]
        assert any("HttpOnly" in value and "Secure" in value and "Path=/" in value for value in flags)
        assert client.get("/api/v1/novels").status_code == 401
        state, secret = enroll(client, challenge)
        assert client.get("/api/v1/novels").headers["cache-control"] == "no-store"
        assert client.post("/api/v1/admin/library/rescan", headers=headers(state)).status_code == 403
        assert client.post("/api/v1/auth/logout").status_code == 403
        with app.state.db.read() as conn:
            assert secret.encode() not in conn.execute("SELECT secret FROM users").fetchone()[0]
            raw = client.cookies.get("__Host-nr_session")
            assert conn.execute("SELECT 1 FROM sessions WHERE token=?", (raw,)).fetchone() is None
        other = TestClient(app, base_url=ORIGIN)
        verify = login(other)
        assert verify.json()["stage"] == "verify"
        duplicate = other.post(
            "/api/v1/auth/totp/verify",
            headers=headers(verify.json()),
            json={"code": pyotp.TOTP(secret).now()},
        )
        assert duplicate.status_code == 401
        recovered = login(other, recovery=True)
        status = other.post(
            "/api/v1/auth/recovery/verify",
            headers=headers(recovered.json()),
            json={"code": state["recovery_codes"][0]},
        )
        assert status.json()["stage"] == "enroll"
        assert client.get("/api/v1/me").status_code == 401
        assert other.get("/api/v1/me").status_code == 401
        latest, _ = enroll(other, status)
        assert other.post("/api/v1/auth/logout", headers=headers(latest)).status_code == 200
        assert other.get("/api/v1/me").status_code == 401


def test_password_change_requires_existing_factors_and_rotates_sessions(config, auth_clock):
    app = create_app(config)
    endpoint = "/api/v1/auth/password"
    new_password = PASSWORD + " renewed"
    with TestClient(app, base_url=ORIGIN):
        client, state, secret = make_session(app, now=auth_clock.now)
        other = TestClient(app, base_url=ORIGIN)
        auth_clock.now += 30
        challenge = login(other)
        logged_in = other.post(
            "/api/v1/auth/totp/verify",
            headers=headers(challenge.json()),
            json={"code": pyotp.TOTP(secret).at(auth_clock.now)},
        )
        assert logged_in.status_code == 200
        body = {"current_password": PASSWORD, "new_password": new_password}
        assert client.put(endpoint, json=body).status_code == 403
        assert client.put(endpoint, headers=headers(state), json=body).json()["error"] == "invalid_code"
        assert (
            client.put(endpoint, headers=headers(state), json=body | {"current_password": "wrong"}).json()[
                "error"
            ]
            == "invalid_current_password"
        )
        old_cookie = client.cookies.get("__Host-nr_session")
        auth_clock.now += 30
        response = client.put(
            endpoint, headers=headers(state), json=body | {"code": pyotp.TOTP(secret).at(auth_clock.now)}
        )
        assert response.status_code == 200, response.text
        assert response.json()["csrf"] != state["csrf"]
        assert client.cookies.get("__Host-nr_session") != old_cookie
        assert client.get("/api/v1/me").json()["totp_enabled"] is True
        assert other.get("/api/v1/me").status_code == 401
        assert login(other).json()["error"] == "invalid_credentials"
        assert login(other, password=new_password).json()["stage"] == "verify"


def test_admin_creates_users_and_changes_roles(config):
    app = create_app(config)
    endpoint = "/api/v1/admin/users"
    with TestClient(app, base_url=ORIGIN) as guest:
        assert (
            guest.get("/admin/users", follow_redirects=False).headers["location"]
            == "/login?next=/admin/users"
        )
        credentials = {"username": "new-reader", "password": PASSWORD, "role": "reader"}
        assert guest.get(endpoint).status_code == 401
        assert guest.post(endpoint, json=credentials).status_code == 401
        admin, admin_state, _ = make_session(app, "librarian", "admin")
        reader, reader_state, _ = make_session(app)
        assert reader.get("/admin/users").status_code == 403
        assert reader.get(endpoint).status_code == 403
        assert reader.post(endpoint, headers=headers(reader_state), json=credentials).status_code == 403
        assert admin.post(endpoint, json=credentials).status_code == 403
        created = admin.post(endpoint, headers=headers(admin_state), json=credentials)
        assert created.status_code == 201, created.text
        assert (
            admin.post(
                endpoint, headers=headers(admin_state), json=credentials | {"username": "NEW-READER"}
            ).json()["error"]
            == "username_taken"
        )
        accounts = admin.get(endpoint).json()["items"]
        admin_id = next(account["id"] for account in accounts if account["is_current"])
        role_path = f"{endpoint}/{created.json()['id']}/role"
        self_path = f"{endpoint}/{admin_id}/role"
        assert (
            admin.put(self_path, headers=headers(admin_state), json={"role": "reader"}).json()["error"]
            == "last_admin"
        )
        assert reader.put(role_path, headers=headers(reader_state), json={"role": "admin"}).status_code == 403
        new_reader = TestClient(app, base_url=ORIGIN)
        _, secret = enroll(new_reader, login(new_reader, "new-reader"))
        assert new_reader.get(endpoint).status_code == 403
        assert admin.put(role_path, headers=headers(admin_state), json={"role": "admin"}).status_code == 200
        assert new_reader.get("/api/v1/me").status_code == 401
        # The existing authenticator remains attached to the account after the role change.
        assert login(new_reader, "new-reader").json()["stage"] == "verify"
        with app.state.db.read() as conn:
            row = conn.execute("SELECT id,secret FROM users WHERE name='new-reader'").fetchone()
            assert app.state.auth.decrypt(row["secret"], row["id"]) == secret
        changed = admin.put(self_path, headers=headers(admin_state), json={"role": "reader"})
        assert changed.json()["requires_login"] is True
        assert admin.get("/api/v1/me").status_code == 401


def test_totp_setup_and_replacement_are_session_bound(paths, auth_clock):
    app = create_app(
        Config(paths | {"PUBLIC_ORIGIN": ORIGIN, "TOTP_REQUIRED": "false", "WATCH_LIBRARY": "false"})
    )
    start = "/api/v1/auth/totp/setup"
    confirm = "/api/v1/auth/totp/setup/confirm"
    with TestClient(app, base_url=ORIGIN) as client:
        create_user(app.state.db, "reader", PASSWORD, "reader")
        state = login(client).json()
        other = TestClient(app, base_url=ORIGIN)
        other_state = login(other).json()
        assert client.get("/api/v1/me").json()["totp_enabled"] is False
        assert client.post(start).status_code == 403
        setup = client.post(start, headers=headers(state))
        assert setup.status_code == 200, setup.text
        assert setup.headers["cache-control"] == "no-store"
        secret = setup.json()["secret"]
        code = {"code": pyotp.TOTP(secret).at(auth_clock.now)}
        assert (
            other.post(confirm, headers=headers(other_state), json=code).json()["error"]
            == "challenge_expired"
        )
        activated = client.post(confirm, headers=headers(state), json=code)
        assert activated.status_code == 200, activated.text
        codes = activated.json()["recovery_codes"]
        assert len(set(codes)) == 10
        assert other.get("/api/v1/me").status_code == 401
        assert client.get("/api/v1/me").json()["totp_enabled"] is True
        state = activated.json()
        replacement = client.post(start, headers=headers(state))
        assert replacement.status_code == 200, replacement.text
        new_secret = replacement.json()["secret"]
        assert new_secret != secret
        with app.state.db.read() as conn:
            row = conn.execute("SELECT id,secret FROM users").fetchone()
            assert app.state.auth.decrypt(row["secret"], row["id"]) == secret
        new_otp = pyotp.TOTP(new_secret)
        assert (
            client.post(
                confirm, headers=headers(state), json={"code": new_otp.at(auth_clock.now)}
            ).status_code
            == 401
        )
        auth_clock.now += 30
        rotated = client.post(
            confirm,
            headers=headers(state),
            json={
                "code": new_otp.at(auth_clock.now),
                "current_code": pyotp.TOTP(secret).at(auth_clock.now),
            },
        )
        assert rotated.status_code == 200, rotated.text
        rotated_codes = rotated.json()["recovery_codes"]
        assert not set(codes).intersection(rotated_codes)
        auth_clock.now += 30
        reissue = client.post(
            "/api/v1/auth/recovery/reissue",
            headers=headers(rotated.json()),
            json={
                "code": new_otp.at(auth_clock.now),
            },
        )
        assert reissue.status_code == 200, reissue.text
        assert not set(rotated_codes).intersection(reissue.json()["recovery_codes"])
        recovery = login(other, recovery=True)
        assert (
            other.post(
                "/api/v1/auth/recovery/verify",
                headers=headers(recovery.json()),
                json={"code": rotated_codes[0]},
            ).json()["error"]
            == "invalid_code"
        )
        auth_clock.now += 30
        challenge = login(other)
        verified = other.post(
            "/api/v1/auth/totp/verify",
            headers=headers(challenge.json()),
            json={"code": pyotp.TOTP(new_secret).at(auth_clock.now)},
        )
        assert verified.status_code == 200, verified.text


def test_atomic_rate_and_proxy(paths):
    config = Config(
        paths
        | {
            "PUBLIC_ORIGIN": ORIGIN,
            "SCAN_ON_STARTUP": "false",
            "WATCH_LIBRARY": "false",
            "LOGIN_IP_MAX_ATTEMPTS": "7",
            "TRUSTED_PROXY_CIDRS": "192.0.2.3/32",
        }
    )
    app = create_app(config)
    with TestClient(app, base_url=ORIGIN, client=("192.0.2.8", 2345)) as client:
        assert client.get("/healthz", headers={"host": "another.test"}).status_code == 400
        csrf = client.get("/api/v1/auth/nonce").json()
        assert (
            client.post(
                "/api/v1/auth/login",
                headers=headers(csrf) | {"origin": "https://another.test"},
                json={"username": "reader", "password": PASSWORD},
            ).status_code
            == 403
        )

        def attempt(number):
            return client.post(
                "/api/v1/auth/login",
                headers=headers(csrf) | {"x-forwarded-for": f"198.51.100.{number}"},
                json={"username": f"unknown{number}", "password": PASSWORD},
            )

        with ThreadPoolExecutor(max_workers=4) as executor:
            replies = list(executor.map(attempt, range(1, 11)))
        assert sum(response.status_code == 429 for response in replies) == 4
        assert all(int(r.headers["retry-after"]) > 0 for r in replies if r.status_code == 429)
        proxy = TestClient(app, base_url=ORIGIN, client=("192.0.2.3", 1234))
        nonce = proxy.get("/api/v1/auth/nonce").json()
        response = proxy.post(
            "/api/v1/auth/login",
            headers=headers(nonce) | {"x-forwarded-for": "198.51.100.1"},
            json={"username": "reader", "password": PASSWORD},
        )
        assert response.status_code == 401
        limiter = app.state.auth
        for _ in range(config.rates["login"][0]):
            limiter.limit("login", "persistent", now=100)
        try:
            limiter.limit("login", "persistent", now=101)
        except Problem as error:
            assert error.status == 429
        else:
            raise AssertionError("account limited attempts should be rejected")
        limiter.limit("login", "persistent", now=401)


def test_revision_ownership_and_scan_preservation(config):
    demo_books(config.library)
    app = create_app(config)
    with TestClient(app, base_url=ORIGIN):
        assert app.state.library.scan() == "ok"
        reader, state, _ = make_session(app)
        admin, admin_state, _ = make_session(app, "librarian", "admin")
        assert admin.get("/api/v1/admin/library/status").status_code == 200
        book = next(
            item for item in reader.get("/api/v1/novels").json()["items"] if item["chapter_count"] > 1
        )
        chapters = reader.get(f"/api/v1/novels/{book['id']}/chapters?limit=2").json()
        first, second = [value["id"] for value in chapters["items"]]
        assert chapters["next_offset"] == 2
        content = reader.get(f"/api/v1/chapters/{first}/content").json()
        combined = reader.get(f"/api/v1/chapters/{first}/content?include_chapter=true").json()
        assert combined.pop("chapter") == reader.get(f"/api/v1/chapters/{first}").json()
        assert combined == content
        assert '<img onerror="example">' in content["lines"][4]["text"]
        progress = f"/api/v1/progress/{first}"
        assert admin.get(progress).json()["offset_utf16"] is None
        update = {
            "content_version": content["content_version"],
            "offset_utf16": 4,
            "expected_chapter_revision": 0,
            "expected_novel_revision": 0,
        }
        assert reader.put(progress, json=update).status_code == 403
        write = reader.put(progress, json=update, headers=headers(state))
        assert write.status_code == 200, write.text
        assert write.json()["offset_utf16"] == 4
        assert (
            reader.put(progress, json=update, headers=headers(state)).json()["error"] == "progress_conflict"
        )
        second_meta = reader.get(f"/api/v1/chapters/{second}").json()
        assert (
            reader.put(
                f"/api/v1/progress/{second}",
                json=update
                | {
                    "content_version": second_meta["content_version"],
                },
                headers=headers(state),
            ).status_code
            == 409
        )
        mark = reader.post(
            progress + "/completion",
            headers=headers(state),
            json={
                "completed": True,
                "expected_chapter_revision": 1,
            },
        )
        assert mark.status_code == 200 and mark.json()["completed_at"]
        assert admin.get(progress).json()["offset_utf16"] is None
        prefs = reader.get("/api/v1/settings").json()
        prefs["settings"]["font_size"] = 23
        assert (
            reader.put(
                "/api/v1/settings",
                headers=headers(state),
                json={
                    "settings": prefs["settings"],
                    "expected_revision": prefs["revision"],
                },
            ).status_code
            == 200
        )
        assert admin.get("/api/v1/settings").json()["settings"]["font_size"] == 19
        missing = config.library.with_name("temporarily-unmounted")
        config.library.rename(missing)
        assert app.state.library.scan() == "failed"
        assert reader.get("/api/v1/novels").json()["items"]
        missing.rename(config.library)
        (config.library / "달빛 도서관" / "1.txt").unlink()
        assert app.state.library.scan() == "ok"
        assert reader.get(progress).json()["offset_utf16"] == 4
        assert reader.get(f"/api/v1/chapters/{first}/content").status_code == 404
        assert reader.get(progress).json()["available"] == 0
        (config.library / "달빛 도서관" / "1.txt").write_text("돌아온 회차\n", encoding="utf-8")
        assert app.state.library.scan() == "ok"
        assert reader.get(f"/api/v1/chapters/{first}/content").json()["lines"][0]["text"] == "돌아온 회차"
        assert reader.get(progress).json()["offset_utf16"] == 4
        with app.state.db.read() as conn:
            assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert admin.post("/api/v1/admin/library/rescan", headers=headers(admin_state)).status_code == 202


@pytest.mark.parametrize("watch", [True, False])
def test_library_reconciles_file_changes_automatically(paths, watch):
    config = Config(
        paths
        | {
            "PUBLIC_ORIGIN": ORIGIN,
            "SCAN_ON_STARTUP": "false",
            "WATCH_LIBRARY": str(watch).lower(),
            "SCAN_INTERVAL": "86400" if watch else "1",
            "SCAN_DEBOUNCE_MS": "100",
        }
    )
    app = create_app(config)
    marker = config.library / "새 작품.txt"
    with TestClient(app, base_url=ORIGIN):

        def wait_available(expected):
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                with app.state.db.read() as conn:
                    row = conn.execute(
                        "SELECT id,available FROM chapters WHERE path=?", (marker.name,)
                    ).fetchone()
                if row and row["available"] == expected:
                    return row["id"]
                time.sleep(0.05)
            raise AssertionError("Library index did not converge")

        marker.write_text("합성 본문\n", encoding="utf-8")
        chapter_id = wait_available(1)
        marker.unlink()
        assert wait_available(0) == chapter_id
        marker.write_text("복구한 합성 본문\n", encoding="utf-8")
        assert wait_available(1) == chapter_id


def test_bootstrap_migration_and_backup(paths, tmp_path):
    secret_file = tmp_path / "password"
    secret_file.write_text(PASSWORD)
    secret_file.chmod(0o600)
    options = paths | {
        "PUBLIC_ORIGIN": ORIGIN,
        "SCAN_ON_STARTUP": "false",
        "WATCH_LIBRARY": "false",
        "BOOTSTRAP_ADMIN_USERNAME": "founder",
        "BOOTSTRAP_ADMIN_PASSWORD_FILE": str(secret_file),
    }
    app = create_app(Config(options))
    with TestClient(app, base_url=ORIGIN) as client:
        state, _ = enroll(client, login(client, "founder"))
        assert client.get("/api/v1/me").json()["role"] == "admin"
        cookie = client.cookies.get("__Host-nr_session")
        app.state.db.migrate()
    target = tmp_path / "restored"
    shutil.copytree(options["DATA_PATH"], target)
    secret_file.unlink()
    restored = create_app(Config(options | {"DATA_PATH": str(target)}))
    with TestClient(restored, base_url=ORIGIN) as client:
        client.cookies.set("__Host-nr_session", cookie)
        assert client.get("/api/v1/me").status_code == 200
        assert client.post("/api/v1/auth/logout", headers=headers(state)).status_code == 200


def test_expiry_and_payload_policy(config):
    app = create_app(config)
    with TestClient(app, base_url=ORIGIN) as client:
        reader, _state, _ = make_session(app)
        with app.state.db.write() as conn:
            account = conn.execute("SELECT id FROM users").fetchone()[0]
            conn.execute("UPDATE sessions SET last_seen=?", (int(time.time()) - config.session_idle,))
        assert reader.get("/api/v1/me").status_code == 401
        assert client.post("/api/v1/auth/login", content=b"x" * (config.max_json + 1)).status_code == 413
        with app.state.db.write() as conn:
            clear_access(conn, account, reset_factor=True)
        challenge = login(reader)
        with app.state.db.write() as conn:
            conn.execute("UPDATE challenges SET expires=0")
        assert (
            reader.post("/api/v1/auth/totp/enroll/start", headers=headers(challenge.json())).status_code
            == 401
        )


def test_production_session_lasts_ninety_days_of_inactivity_across_restart(paths, auth_clock):
    lifetime = 7_776_000
    options = paths | {
        "PUBLIC_ORIGIN": ORIGIN,
        "SCAN_ON_STARTUP": "false",
        "WATCH_LIBRARY": "false",
        "SESSION_LIFETIME": str(lifetime),
        "SESSION_IDLE_TIMEOUT": str(lifetime),
    }
    start = auth_clock.now
    app = create_app(Config(options))
    with TestClient(app, base_url=ORIGIN) as client:
        create_user(app.state.db, "reader", PASSWORD, "reader")
        challenge = login(client)
        setup = client.post("/api/v1/auth/totp/enroll/start", headers=headers(challenge.json()))
        response = client.post(
            "/api/v1/auth/totp/enroll/confirm",
            headers=headers(challenge.json()),
            json={"code": pyotp.TOTP(setup.json()["secret"]).at(start)},
        )
        assert response.status_code == 200
        session_header = next(
            value for value in response.headers.get_list("set-cookie") if value.startswith("__Host-nr_session=")
        )
        cookie = SimpleCookie(session_header)["__Host-nr_session"]
        assert cookie["max-age"] == str(lifetime)
        assert cookie["secure"] and cookie["httponly"] and cookie["path"] == "/"
        with app.state.db.read() as conn:
            session = conn.execute("SELECT expires, last_seen FROM sessions").fetchone()
            assert tuple(session) == (start + lifetime, start)

    restarted = create_app(Config(options))
    with TestClient(restarted, base_url=ORIGIN, cookies={cookie.key: cookie.value}) as client:
        auth_clock.now = start + lifetime - 1
        assert client.get("/api/v1/me").status_code == 200
        auth_clock.now = start + lifetime
        assert client.get("/api/v1/me").status_code == 401


def test_index_two_thousand(config):
    works = config.library / "Mass"
    works.mkdir()
    for chapter in range(1, 2001):
        (works / f"{chapter}.txt").write_text("합성 본문", encoding="utf-8")
    (works / "Episode-10.TXT").write_text("duplicate", encoding="utf-8")
    (works / "8002.txt").write_text("gap", encoding="utf-8")
    (works / "symbol.txt").symlink_to(works / "1.txt")
    os.mkfifo(works / "pipe.txt")
    (works / "nested").mkdir()
    app = create_app(config)
    with TestClient(app, base_url=ORIGIN):
        start = time.perf_counter()
        assert app.state.library.scan() == "ok"
        print(f"2002 chapter cold scan: {(time.perf_counter() - start) * 1000:.1f} ms")
        admin, _, _ = make_session(app, "librarian", "admin")
        first_scan = admin.get("/api/v1/library/status").json()["latest"]
        start = time.perf_counter()
        assert app.state.library.scan() == "ok"
        print(f"2002 chapter warm scan: {(time.perf_counter() - start) * 1000:.1f} ms")
        data = admin.get("/api/v1/admin/library/status").json()
        assert data["latest"]["id"] != first_scan["id"]
        assert data["latest"]["revision"] == first_scan["revision"]
        assert data["latest"]["chapters"] == 2002
        assert data["latest"]["warnings"] == {"nested": 1, "duplicate_number": 2, "gap_before": 1}
        novel = admin.get("/api/v1/novels").json()["items"][0]
        start = time.perf_counter()
        listing = admin.get(f"/api/v1/novels/{novel['id']}/chapters").json()
        print(f"100 chapter authenticated listing: {(time.perf_counter() - start) * 1000:.1f} ms")
        assert [row["number"] for row in listing["items"][:12]] == [*range(1, 11), 10, 11]
        assert listing["next_offset"] == 100


def test_categories_search_and_cover_selection(config):
    from PIL import Image

    demo_books(config.library)
    book = config.library / "달빛 도서관"
    (book / "metadata.json").write_text('{"category":"무협","author":"Alba","cover":"../../cover.jpg"}')
    (book / "1-invalid.jpg").write_bytes(b"malformed")
    Image.new("RGB", (24, 32), "blue").save(book / "2-sky.jpg")
    Image.new("RGB", (24, 32), "red").save(book / "10-red.png")
    app = create_app(config)
    with TestClient(app, base_url=ORIGIN) as client:
        assert app.state.library.scan() == "ok"
        assert client.get("/api/v1/novels/categories").status_code == 401
        reader, _, _ = make_session(app)
        assert reader.get("/api/v1/novels/categories").json() == {"items": ["무협"], "total": 2}
        combined = reader.get("/api/v1/novels?include_shelf=true").json()
        summary = combined.pop("shelf")
        assert summary.pop("manual_enabled") is False
        assert summary.pop("revision") == reader.get("/api/v1/library/status").json()["latest"]["revision"]
        assert summary == {"items": ["무협"], "total": 2}
        assert combined == reader.get("/api/v1/novels").json()
        result = reader.get("/api/v1/novels", params={"q": "ＡＬＢＡ", "category": "무협"}).json()["items"]
        assert len(result) == 1 and result[0]["category"] == "무협"
        assert reader.get("/api/v1/novels", params={"q": "달빛", "category": "음악"}).json()["items"] == []
        route = "/api/v1/novels/" + result[0]["id"] + "/cover"
        with app.state.db.read() as conn:
            selected = conn.execute("SELECT cover FROM novels WHERE id = ?", (result[0]["id"],)).fetchone()
        assert selected["cover"] == "달빛 도서관/2-sky.jpg"
        assert client.get(route).status_code == 401
        assert reader.get(route).headers["content-type"] == "image/jpeg"
        (book / "metadata.json").write_text('{"category":"판타지","cover":"10-red.png"}')
        Image.new("RGB", (24, 32), "green").save(book / "cover.png")
        assert app.state.library.scan() == "ok"
        assert reader.get("/api/v1/novels/categories").json()["items"] == ["판타지"]
        with app.state.db.read() as conn:
            selected = conn.execute("SELECT cover FROM novels WHERE id = ?", (result[0]["id"],)).fetchone()
        assert selected["cover"] == "달빛 도서관/10-red.png"


def test_reset_reading_preserves_other_users_and_rejects_stale_writes(config):
    demo_books(config.library)
    app = create_app(config)
    with TestClient(app, base_url=ORIGIN):
        assert app.state.library.scan() == "ok"
        reader, auth, _ = make_session(app)
        other, other_auth, _ = make_session(app, "another")
        works = reader.get("/api/v1/novels").json()["items"]
        first, second = [work["id"] for work in works]
        routes = []
        for novel_id in (first, second):
            chapter = reader.get(f"/api/v1/novels/{novel_id}/chapters").json()["items"][0]
            meta = reader.get(f"/api/v1/chapters/{chapter['id']}").json()
            route = f"/api/v1/progress/{chapter['id']}"
            body = {
                "content_version": meta["content_version"],
                "offset_utf16": 1,
                "expected_chapter_revision": 0,
                "expected_novel_revision": 0,
            }
            assert reader.put(route, json=body, headers=headers(auth)).status_code == 200
            assert other.put(route, json=body, headers=headers(other_auth)).status_code == 200
            routes.append((route, body))

        reset = f"/api/v1/novels/{first}/reading-progress"
        assert reader.delete(reset).status_code == 403
        assert reader.delete(reset, headers=headers(auth)).status_code == 204
        first_route, first_body = routes[0]
        erased = reader.get(first_route).json()
        assert erased["offset_utf16"] is None and erased["resume_chapter_id"] is None
        assert erased["reading_epoch"] == "0:1"
        assert not reader.get(f"/api/v1/novels/{first}").json()["has_progress"]
        assert (
            reader.put(first_route, json=first_body, headers=headers(auth)).json()["error"] == "reading_reset"
        )
        assert (
            reader.post(
                first_route + "/completion",
                headers=headers(auth),
                json={
                    "completed": True,
                    "expected_chapter_revision": 0,
                },
            ).json()["error"]
            == "reading_reset"
        )
        assert (
            reader.put(
                first_route,
                json=first_body
                | {
                    "reading_epoch": erased["reading_epoch"],
                },
                headers=headers(auth),
            ).status_code
            == 200
        )
        assert reader.get(routes[1][0]).json()["offset_utf16"] == 1

        assert reader.delete("/api/v1/reading-progress", headers=headers(auth)).status_code == 204
        assert reader.get("/api/v1/novels?recent=true").json()["items"] == []
        for route, _ in routes:
            progress = reader.get(route).json()
            assert progress["reading_epoch"] == "1:0" and progress["offset_utf16"] is None
            assert other.get(route).json()["offset_utf16"] == 1
        assert len(other.get("/api/v1/novels?recent=true").json()["items"]) == 2
        assert len(reader.get("/api/v1/novels").json()["items"]) == 2


def test_automatic_completion_is_personal(config):
    demo_books(config.library)
    app = create_app(config)
    with TestClient(app, base_url=ORIGIN):
        app.state.library.scan()
        reader, state, _ = make_session(app)
        other, _, _ = make_session(app, "second")
        auth = headers(state)
        novels = "/api/v1/novels"
        single = reader.get(novels + "?q=한").json()["items"][0]
        assert single["reading_state"] == "unread"
        one = novels + "/" + single["id"]
        only_chapter = reader.get(one + "/jump?episode=1").json()["id"]
        assert reader.post(
            f"/api/v1/progress/{only_chapter}/completion",
            json={"completed": True, "expected_chapter_revision": 0},
            headers=auth,
        ).is_success
        assert reader.get(one).json()["reading_state"] == "finished"
        assert other.get(one).json()["reading_state"] == "unread"


def test_personal_shelf_bookmarks_and_rename(config):
    demo_books(config.library)
    app = create_app(config)
    with TestClient(app, base_url=ORIGIN):
        app.state.library.scan()
        reader, state, _ = make_session(app)
        other, _, _ = make_session(app, "second")
        auth = headers(state)
        novels = "/api/v1/novels"
        book = reader.get(novels + "?q=달빛").json()["items"][0]
        base = novels + "/" + book["id"]
        chapter = reader.get(base + "/jump?episode=2").json()["id"]
        assert reader.get(base + "/jump?episode=15").status_code == 404
        path = f"/api/v1/chapters/{chapter}"
        meta = reader.get(path).json()
        mark = {"content_version": meta["content_version"], "offset_utf16": 4}
        progress = mark | {"expected_chapter_revision": 0, "expected_novel_revision": 0}
        assert reader.put("/api/v1/progress/" + chapter, json=progress, headers=auth).is_success
        assert reader.get(base).json()["work_pct"] > 0
        for _ in range(2):
            assert reader.post(path + "/bookmarks", json=mark, headers=auth).status_code == 204
        marks = reader.get(base + "/bookmarks").json()["items"]
        assert len(marks) == 1 and marks[0]["offset_utf16"] == 4
        assert not other.get(base + "/bookmarks").json()["items"]
        deletion = "/api/v1/bookmarks/" + marks[0]["id"]
        other.delete(deletion, headers=headers(other.get("/api/v1/me").json()))
        assert reader.get(base + "/bookmarks").json()["items"] == marks
        options = {"hidden": True, "favorite": True}
        assert reader.patch(base + "/shelf", json=options, headers=auth).status_code == 204
        assert not reader.get(novels + "?recent=true").json()["items"]
        filtered = novels + "?favorites=true&reading=reading&sort=added"
        assert reader.get(filtered).json()["items"][0]["id"] == book["id"]
        assert not other.get(filtered).json()["items"]
        assert reader.patch(base + "/shelf", json={"status": "finished"}, headers=auth).status_code == 422
        assert reader.get(base).json()["reading_state"] == "reading"
        assert reader.patch(base + "/shelf", json={"status": "auto", "hidden": False}, headers=auth).is_success
        assert reader.get(base).json()["reading_state"] == "reading"
        folder = config.library / "달빛 도서관"
        (folder / "2.txt").rename(folder / "2 새 제목.txt")
        assert app.state.library.scan() == "ok"
        assert reader.get(path).json()["filename"] == "2 새 제목.txt"
        assert reader.get(base).json()["resume_chapter_id"] == chapter
        assert reader.get(base + "/bookmarks").json()["items"] == marks
        assert reader.delete(deletion, headers=auth).status_code == 204
        assert not reader.get(base + "/bookmarks").json()["items"]
        shutil.copyfile(folder / "2 새 제목.txt", folder / "복제.txt")
        (folder / "2 새 제목.txt").rename(folder / "다른 이름.txt")
        assert app.state.library.scan() == "ok"
        assert reader.get(path).status_code == 404


def test_upgrade_preserves_existing_reading_data(tmp_path):
    from pathlib import Path

    from app.db import Database

    database = Database(tmp_path)
    scripts = Path("app/migrations")
    with database.write() as conn:
        for name in ("001.sql", "002.sql"):
            conn.executescript((scripts / name).read_text())
        conn.execute("PRAGMA user_version = 2")
        conn.execute(
            "INSERT INTO users(id,name,display,password,role,created_at) VALUES('u','u','U','x','reader',1)"
        )
        conn.execute("INSERT INTO novels VALUES('n','book','Book','{}',NULL,1)")
        conn.execute("INSERT INTO chapters VALUES('c','n','book/a.txt','a',1,0,10,1,1,NULL)")
        conn.execute("INSERT INTO resume VALUES('u','n','c',5,1)")
        conn.execute("INSERT INTO progress(user_id,chapter_id,offset_utf16,revision,updated_at)"
                     " VALUES('u','c',42,5,1)")
    database.migrate()
    database.migrate()
    with database.read() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
        assert conn.execute("SELECT chapter_id FROM resume").fetchone()[0] == "c"
        assert conn.execute("SELECT offset_utf16 FROM progress").fetchone()[0] == 42
        assert conn.execute("SELECT count(*) FROM bookmarks").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM shelf_state").fetchone()[0] == 0
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
