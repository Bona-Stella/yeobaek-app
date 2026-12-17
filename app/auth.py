import base64
import hashlib
import hmac
import io
import ipaddress
import logging
import os
import re
import secrets
import sqlite3
import stat
import threading
import time
import unicodedata
import uuid
from typing import Annotated, Literal
from urllib.parse import urlsplit

import pyotp
import segno
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from pyotp.exceptions import OTPVerificationError

from .db import Problem

router = APIRouter(prefix="/api/v1")
log = logging.getLogger("uvicorn.error")
hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
hash_slots = threading.BoundedSemaphore(4)
NAME = re.compile(r"[a-z0-9][a-z0-9_.-]{2,63}\Z")
TOKEN = re.compile(r"[a-zA-Z0-9_-]{43}\Z")
Role = Literal["admin", "reader"]


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def token():
    return secrets.token_urlsafe(32)


def normalize(value):
    name = unicodedata.normalize("NFKC", value).strip().casefold()
    if not NAME.fullmatch(name) or name in {"root", "system", "anonymous"}:
        raise ValueError("Username must be 3–64 ASCII letters, digits, dots, hyphens or underscores")
    return name


def password_valid(value, minimum=1):
    try:
        return minimum <= len(value) <= 256 and len(value.encode("utf-8")) <= 1024
    except UnicodeError:
        return False


def create_user(db, username, password, role, fresh_only=False):
    name = normalize(username)
    if not password_valid(password, 15):
        raise ValueError("Password must be 15–256 characters and at most 1024 UTF-8 bytes")
    encoded = hasher.hash(password)
    with db.write() as conn:
        if fresh_only and conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            return
        insert_user(conn, name, username.strip(), encoded, role)


def insert_user(conn, name, display, encoded, role):
    user_id = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO users(id,name,display,password,role,created_at) VALUES(?,?,?,?,?,?)",
        (user_id, name, display, encoded, role, int(time.time())),
    )
    return user_id


def bootstrap(config, db, fresh_database):
    if not config.bootstrap_user or not fresh_database:
        return
    fd = os.open(config.bootstrap_file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o007:
            raise RuntimeError("Bootstrap secret must be a private regular file")
        password = source.read(1027).decode("utf-8").removesuffix("\n").removesuffix("\r")
    create_user(db, config.bootstrap_user, password, "admin", fresh_only=True)


class Auth:
    def __init__(self, config, db):
        self.config = config
        self.db = db
        path = config.data / "auth.key"
        if not path.exists():
            with db.read() as conn:
                encrypted = conn.execute(
                    "SELECT EXISTS(SELECT 1 FROM users WHERE secret IS NOT NULL) OR "
                    "EXISTS(SELECT 1 FROM challenges WHERE pending IS NOT NULL) OR "
                    "EXISTS(SELECT 1 FROM sessions)"
                ).fetchone()[0]
            if encrypted:
                raise RuntimeError("Authentication key is missing from existing data")
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "wb") as out:
                out.write(secrets.token_bytes(64))
                out.flush()
                os.fsync(out.fileno())
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
                raise RuntimeError("Authentication key must be a 0600 regular file")
            key = source.read(65)
        if len(key) != 64:
            raise RuntimeError("Invalid authentication key")
        self.aead = AESGCM(key[:32])
        self.mac = key[32:]
        self.dummy = hasher.hash(token())

    def signed(self, purpose, value):
        return hmac.new(self.mac, f"{purpose}:{value}".encode(), "sha256").hexdigest()

    def encrypt(self, value, user_id):
        nonce = secrets.token_bytes(12)
        return b"\x01" + nonce + self.aead.encrypt(nonce, value.encode(), user_id.encode())

    def decrypt(self, value, user_id):
        if value[0] != 1:
            raise RuntimeError("Unknown key version")
        return self.aead.decrypt(value[1:13], value[13:], user_id.encode()).decode()

    def cookie(self, kind):
        prefix = "__Host-" if self.config.secure else ""
        return f"{prefix}nr_{kind}"

    def get_cookie(self, request, kind):
        value = request.cookies.get(self.cookie(kind), "")
        return value if TOKEN.fullmatch(value) else ""

    def set_cookie(self, response, kind, value, max_age):
        response.set_cookie(
            self.cookie(kind),
            value,
            max_age=max_age,
            secure=self.config.secure,
            httponly=True,
            samesite="lax",
            path="/",
        )

    def remove_cookie(self, response, kind):
        self.set_cookie(response, kind, "", 0)

    def csrf(self, request, kind, raw):
        origin = request.headers.get("origin")
        if not origin and (referer := request.headers.get("referer")):
            parsed = urlsplit(referer)
            origin = f"{parsed.scheme}://{parsed.netloc}"
        sent = request.headers.get("x-csrf-token", "")
        if kind == "pre":
            issued, sep, _mac = sent.partition(".")
            now = int(time.time())
            if (
                not sep
                or not issued.isascii()
                or not issued.isdecimal()
                or len(issued) > 12
                or not 0 <= now - int(issued) <= self.config.challenge_life
                or origin != self.config.origin
                or not raw
                or not sent.isascii()
                or not hmac.compare_digest(sent, f"{issued}." + self.signed(kind, f"{issued}:{raw}"))
            ):
                raise Problem(403, "csrf")
            return
        if (
            origin != self.config.origin
            or not raw
            or not sent.isascii()
            or not hmac.compare_digest(sent, self.signed(kind, raw))
        ):
            raise Problem(403, "csrf")

    def ip(self, request):
        try:
            peer = ipaddress.ip_address(request.client.host)
        except (AttributeError, ValueError):
            return "unknown"
        if any(peer in network for network in self.config.proxy):
            try:
                forwarded = request.headers.getlist("x-forwarded-for")
                if len(forwarded) == 1:
                    return str(ipaddress.ip_address(forwarded[0].strip()))
            except ValueError:
                pass
        return str(peer)

    def limit(self, action, target, now=None):
        now = int(time.time()) if now is None else now
        count, window = self.config.rates[action]
        key = self.signed("rate", target)
        retry = 0
        with self.db.write() as conn:
            row = conn.execute(
                "SELECT expires, attempts FROM rates WHERE action=? AND target=?", (action, key)
            ).fetchone()
            if row is None:
                conn.execute("DELETE FROM rates WHERE expires<=?", (now,))
                if conn.execute("SELECT COUNT(*) FROM rates").fetchone()[0] >= 30000:
                    retry = window
                else:
                    conn.execute("INSERT INTO rates VALUES(?,?,?,1)", (action, key, now + window))
            elif row["expires"] <= now:
                conn.execute(
                    "UPDATE rates SET expires=?,attempts=1 WHERE action=? AND target=?",
                    (now + window, action, key),
                )
            elif row["attempts"] >= count:
                retry = row["expires"] - now
            else:
                conn.execute(
                    "UPDATE rates SET attempts=attempts+1 WHERE action=? AND target=?", (action, key)
                )
        if retry:
            log.info("rate_limited action=%s", action)
            raise Problem(429, "rate_limited", headers={"Retry-After": str(retry)})

    def issue_challenge(self, conn, response, user_id, purpose, now):
        raw = token()
        conn.execute(
            "INSERT INTO challenges(token,user_id,purpose,expires) VALUES(?,?,?,?)",
            (digest(raw), user_id, purpose, now + self.config.challenge_life),
        )
        self.remove_cookie(response, "pre")
        self.set_cookie(response, "challenge", raw, self.config.challenge_life)
        return {"stage": purpose, "csrf": self.signed("challenge", raw)}

    def issue_session(self, conn, response, user, now):
        raw = token()
        conn.execute(
            "INSERT INTO sessions VALUES(?,?,?,?)",
            (digest(raw), user["id"], now + self.config.session_life, now),
        )
        for kind in ("pre", "challenge"):
            self.remove_cookie(response, kind)
        self.set_cookie(response, "session", raw, self.config.session_life)
        conn.execute(
            "DELETE FROM rates WHERE (action='login' AND target=?) OR (action='totp' AND target=?)",
            (self.signed("rate", user["name"]), self.signed("rate", user["id"])),
        )
        return {"stage": "authenticated", "csrf": self.signed("session", raw)}

    def find_challenge(self, conn, key, purposes, now):
        row = conn.execute(
            "SELECT c.*, u.secret,u.last_step,u.name FROM challenges c "
            "JOIN users u ON u.id=c.user_id WHERE c.token=? AND u.enabled AND c.expires>?",
            (key, now),
        ).fetchone()
        if not row or row["purpose"] not in purposes:
            raise Problem(401, "challenge_expired")
        return row

    def session(self, request, *, writing=False):
        raw = self.get_cookie(request, "session")
        if not raw:
            raise Problem(401, "sign_in_required")
        now = int(time.time())
        key = digest(raw)
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT u.id,u.display,u.role,u.secret IS NOT NULL AS totp_enabled,s.last_seen FROM sessions s "
                "JOIN users u ON s.user_id=u.id WHERE token=? AND u.enabled "
                "AND expires>? AND last_seen>?",
                (key, now, now - self.config.session_idle),
            ).fetchone()
        if not row:
            raise Problem(401, "sign_in_required")
        if writing:
            self.csrf(request, "session", raw)
        if now - row["last_seen"] >= min(30, self.config.session_idle // 10):
            with self.db.write() as conn:
                conn.execute("UPDATE sessions SET last_seen=MAX(last_seen,?) WHERE token=?", (now, key))
        return row


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Login(Strict):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)
    recovery: bool = False


class Code(Strict):
    code: str = Field(max_length=64)


class Reauthenticate(Strict):
    current_password: str = Field(max_length=256)
    code: str = Field(default="", max_length=6)


class PasswordChange(Reauthenticate):
    new_password: str = Field(max_length=256)


class TotpSetupConfirm(Code):
    current_code: str = Field(default="", max_length=6)


class UserRole(Strict):
    role: Role


class NewUser(UserRole):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


def read_user(request: Request):
    auth = request.app.state.auth
    user = auth.session(request)
    auth.limit("read", user["id"])
    return user


def write_user(request: Request):
    auth = request.app.state.auth
    user = auth.session(request, writing=True)
    auth.limit("write", user["id"])
    return user


def require_admin(user):
    if user["role"] != "admin":
        raise Problem(403, "admin_required")


def admin_account(conn, request, user):
    auth = request.app.state.auth
    key = digest(auth.get_cookie(request, "session"))
    require_admin(account_for_change(conn, auth, user["id"], key, int(time.time())))


@router.get("/admin/users")
def list_users(
    request: Request,
    user: Annotated[object, Depends(read_user)],
    offset: int = Query(0, ge=0, le=1_000_000),
):
    require_admin(user)
    with request.app.state.db.read() as conn:
        rows = conn.execute(
            "SELECT id,display AS username,role,enabled FROM users ORDER BY name LIMIT 51 OFFSET ?", (offset,)
        ).fetchall()
    return {
        "items": [dict(row) | {"is_current": row["id"] == user["id"]} for row in rows[:50]],
        "next_offset": offset + 50 if len(rows) > 50 else None,
    }


@router.post("/admin/users", status_code=201)
def add_user(body: NewUser, request: Request, user: Annotated[object, Depends(write_user)]):
    require_admin(user)
    try:
        name = normalize(body.username)
    except ValueError:
        raise Problem(422, "invalid_username") from None
    if not password_valid(body.password, minimum=15):
        raise Problem(422, "invalid_new_password")
    if not hash_slots.acquire(blocking=False):
        raise Problem(503, "auth_busy", headers={"Retry-After": "1"})
    try:
        encoded = hasher.hash(body.password)
    finally:
        hash_slots.release()
    try:
        with request.app.state.db.write() as conn:
            admin_account(conn, request, user)
            user_id = insert_user(conn, name, body.username.strip(), encoded, body.role)
    except sqlite3.IntegrityError as error:
        if error.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_UNIQUE:
            raise
        raise Problem(409, "username_taken") from None
    log.info("admin_user_created role=%s", body.role)
    return {"id": user_id, "username": body.username.strip(), "role": body.role}


@router.put("/admin/users/{user_id}/role")
def set_user_role(
    user_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
    body: UserRole,
    request: Request,
    user: Annotated[object, Depends(write_user)],
):
    require_admin(user)
    with request.app.state.db.write() as conn:
        admin_account(conn, request, user)
        target = conn.execute("SELECT role,enabled FROM users WHERE id=?", (user_id,)).fetchone()
        if target is None:
            raise Problem(404, "user_unavailable")
        changed = target["role"] != body.role
        if changed:
            if (
                target["role"] == "admin"
                and target["enabled"]
                and not conn.execute(
                    "SELECT 1 FROM users WHERE role='admin' AND enabled AND id<>?", (user_id,)
                ).fetchone()
            ):
                raise Problem(409, "last_admin")
            conn.execute("UPDATE users SET role=? WHERE id=?", (body.role, user_id))
            clear_access(conn, user_id)
    if changed:
        log.info("admin_user_role_changed role=%s", body.role)
    return {"role": body.role, "requires_login": changed and user_id == user["id"]}


@router.get("/auth/nonce")
def auth_nonce(request: Request, response: Response):
    auth = request.app.state.auth
    raw = token()
    auth.set_cookie(response, "pre", raw, auth.config.challenge_life)
    issued = int(time.time())
    return {"stage": "login", "csrf": f"{issued}." + auth.signed("pre", f"{issued}:{raw}")}


@router.get("/auth/state")
def auth_state(request: Request, response: Response):
    auth = request.app.state.auth
    try:
        auth.session(request)
    except Problem:
        pass
    else:
        raw = auth.get_cookie(request, "session")
        return {"stage": "authenticated", "csrf": auth.signed("session", raw)}
    raw = auth.get_cookie(request, "challenge")
    if raw:
        try:
            with auth.db.read() as conn:
                row = auth.find_challenge(conn, digest(raw), ("enroll", "verify", "recovery"), time.time())
            return {"stage": row["purpose"], "csrf": auth.signed("challenge", raw)}
        except Problem:
            pass
    return auth_nonce(request, response)


@router.post("/auth/login")
def login(body: Login, request: Request, response: Response):
    auth = request.app.state.auth
    auth.csrf(request, "pre", auth.get_cookie(request, "pre"))
    try:
        name = normalize(body.username)
    except ValueError:
        name = ""
    auth.limit("login", name)
    with auth.db.read() as conn:
        user = conn.execute("SELECT * FROM users WHERE name=?", (name,)).fetchone()
    if not hash_slots.acquire(blocking=False):
        raise Problem(503, "auth_busy", headers={"Retry-After": "1"})
    try:
        encoded = user["password"] if user and user["enabled"] else auth.dummy
        candidate = body.password if password_valid(body.password) else "invalid"
        matched = hasher.verify(encoded, candidate)
        replacement = hasher.hash(candidate) if matched and hasher.check_needs_rehash(encoded) else None
    except VerificationError:
        matched, replacement = False, None
    finally:
        hash_slots.release()
    if not matched or not user or not user["enabled"]:
        log.info("authentication_failed stage=password")
        raise Problem(401, "invalid_credentials")
    now = int(time.time())
    with auth.db.write() as conn:
        current = conn.execute(
            "SELECT * FROM users WHERE id=? AND enabled AND password=?", (user["id"], user["password"])
        ).fetchone()
        if not current:
            raise Problem(401, "invalid_credentials")
        if replacement:
            conn.execute("UPDATE users SET password=? WHERE id=?", (replacement, user["id"]))
        if (
            not auth.config.totp
            and not current["secret"]
            and not current["must_enroll"]
            and not body.recovery
        ):
            return auth.issue_session(conn, response, current, now)
        purpose = ("recovery" if body.recovery else "verify") if current["secret"] else "enroll"
        conn.execute("DELETE FROM challenges WHERE user_id=? AND expires<=?", (current["id"], now))
        return auth.issue_challenge(conn, response, current["id"], purpose, now)


def challenge(request, purposes):
    auth = request.app.state.auth
    raw = auth.get_cookie(request, "challenge")
    auth.csrf(request, "challenge", raw)
    now = int(time.time())
    key = digest(raw)
    with auth.db.read() as conn:
        row = auth.find_challenge(conn, key, purposes, now)
    return auth, key, row, now


@router.post("/auth/totp/enroll/start")
def enroll_start(request: Request):
    auth, key, row, now = challenge(request, ("enroll",))
    with auth.db.write() as conn:
        row = auth.find_challenge(conn, key, ("enroll",), now)
        if row["secret"]:
            raise Problem(401, "challenge_expired")
        if row["pending"]:
            secret = auth.decrypt(row["pending"], row["user_id"])
        else:
            secret = pyotp.random_base32()
            conn.execute(
                "UPDATE challenges SET pending=? WHERE token=?", (auth.encrypt(secret, row["user_id"]), key)
            )
    return totp_setup(secret, row["name"])


def totp_setup(secret, name):
    otp = pyotp.TOTP(secret).provisioning_uri(name=name, issuer_name="Novel Reader")
    output = io.BytesIO()
    segno.make(otp, micro=False).save(output, kind="png", scale=5, border=4)
    return {"secret": secret, "qr": base64.b64encode(output.getvalue()).decode()}


def totp_step(auth, user_id, encrypted, code, now):
    if not encrypted or not re.fullmatch(r"[0-9]{6}", code):
        return -1
    otp = pyotp.TOTP(auth.decrypt(encrypted, user_id))
    try:
        return otp.verify_and_get_timecode(code, for_time=now, valid_window=1)
    except OTPVerificationError:
        return -1


def check_factor(request, response, code, purpose):
    auth, key, row, now = challenge(request, (purpose,))
    auth.limit("totp", row["user_id"], now)
    result = None
    with auth.db.write() as conn:
        row = auth.find_challenge(conn, key, (purpose,), now)
        user_id = row["user_id"]
        if row["attempts"] >= auth.config.rates["totp"][0]:
            raise Problem(
                429, "challenge_exhausted", headers={"Retry-After": str(max(1, row["expires"] - now))}
            )
        conn.execute("UPDATE challenges SET attempts=attempts+1 WHERE token=?", (key,))
        if purpose == "recovery":
            if (
                re.fullmatch(r"[0-9a-fA-F]{32}", code)
                and conn.execute(
                    "DELETE FROM recovery WHERE user_id=? AND code=?",
                    (user_id, digest(code.lower())),
                ).rowcount
            ):
                clear_access(conn, user_id, reset_factor=True)
                result = auth.issue_challenge(conn, response, user_id, "enroll", now)
        else:
            encrypted = row["pending"] if purpose == "enroll" and not row["secret"] else row["secret"]
            if encrypted and not (purpose == "enroll" and row["secret"]):
                step = totp_step(auth, user_id, encrypted, code, now)
                if step > row["last_step"]:
                    conn.execute(
                        "UPDATE users SET secret=?,last_step=?,must_enroll=0 WHERE id=?",
                        (encrypted, step, user_id),
                    )
                    conn.execute("DELETE FROM challenges WHERE token=?", (key,))
                    result = auth.issue_session(conn, response, {"id": user_id, "name": row["name"]}, now)
                    if purpose == "enroll":
                        conn.execute("DELETE FROM challenges WHERE user_id=?", (user_id,))
                        result["recovery_codes"] = issue_recovery(conn, user_id)
    if result is None:
        log.info("authentication_failed stage=second_factor")
        raise Problem(401, "invalid_code")
    return result


def clear_access(conn, user_id, *, reset_factor=False):
    conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    conn.execute("DELETE FROM challenges WHERE user_id=?", (user_id,))
    if reset_factor:
        conn.execute("DELETE FROM recovery WHERE user_id=?", (user_id,))
        conn.execute("UPDATE users SET secret=NULL,last_step=-1,must_enroll=1 WHERE id=?", (user_id,))


def issue_recovery(conn, user_id):
    codes = [secrets.token_hex(16) for _ in range(10)]
    conn.execute("DELETE FROM recovery WHERE user_id=?", (user_id,))
    conn.executemany("INSERT INTO recovery VALUES(?,?)", [(user_id, digest(code)) for code in codes])
    return codes


@router.post("/auth/totp/enroll/confirm")
def enroll_confirm(body: Code, request: Request, response: Response):
    return check_factor(request, response, body.code, "enroll")


@router.post("/auth/totp/verify")
def verify(body: Code, request: Request, response: Response):
    return check_factor(request, response, body.code, "verify")


@router.post("/auth/recovery/verify")
def recovery(body: Code, request: Request, response: Response):
    return check_factor(request, response, body.code.strip(), "recovery")


def account_for_change(conn, auth, user_id, session_key, now):
    row = conn.execute(
        "SELECT u.id,u.name,u.role,u.password,u.secret,u.last_step FROM users u "
        "JOIN sessions s ON s.user_id=u.id "
        "WHERE u.id=? AND u.enabled AND s.token=? AND s.expires>? AND s.last_seen>?",
        (user_id, session_key, now, now - auth.config.session_idle),
    ).fetchone()
    if not row:
        raise Problem(401, "sign_in_required")
    return row


def verify_current_password(auth, account, password, new_password=None):
    auth.limit("login", account["name"])
    if not hash_slots.acquire(blocking=False):
        raise Problem(503, "auth_busy", headers={"Retry-After": "1"})
    try:
        if not password_valid(password) or not hasher.verify(account["password"], password):
            raise Problem(401, "invalid_current_password")
        if new_password is not None:
            if not password_valid(new_password, minimum=15):
                raise Problem(422, "invalid_new_password")
            if new_password == password:
                raise Problem(422, "password_unchanged")
            return hasher.hash(new_password)
    except VerificationError:
        raise Problem(401, "invalid_current_password") from None
    finally:
        hash_slots.release()


def verify_current_totp(auth, account, code, now):
    if not account["secret"]:
        return
    step = totp_step(auth, account["id"], account["secret"], code, now)
    if step < 0:
        raise Problem(401, "invalid_code")
    if step <= account["last_step"]:
        raise Problem(401, "code_reused")
    return step


@router.put("/auth/password")
def change_password(
    body: PasswordChange, request: Request, response: Response, user: Annotated[object, Depends(write_user)]
):
    auth = request.app.state.auth
    user_id = user["id"]
    session_key = digest(auth.get_cookie(request, "session"))
    with auth.db.read() as conn:
        account = account_for_change(conn, auth, user_id, session_key, int(time.time()))
    if account["secret"]:
        auth.limit("totp-ip", auth.ip(request))
        auth.limit("totp", user_id)
    password = verify_current_password(auth, account, body.current_password, body.new_password)
    now = int(time.time())
    with auth.db.write() as conn:
        current = account_for_change(conn, auth, user_id, session_key, now)
        if current["password"] != account["password"]:
            raise Problem(401, "invalid_current_password")
        step = verify_current_totp(auth, current, body.code, now)
        conn.execute(
            "UPDATE users SET password=?,last_step=? WHERE id=?",
            (password, current["last_step"] if step is None else step, user_id),
        )
        clear_access(conn, user_id)
        return auth.issue_session(conn, response, current, now)


@router.post("/auth/totp/setup")
def settings_totp_start(request: Request, user: Annotated[object, Depends(write_user)]):
    auth = request.app.state.auth
    user_id = user["id"]
    raw = auth.get_cookie(request, "session")
    session_key, key = digest(raw), auth.signed("settings_totp", raw)
    now = int(time.time())
    with auth.db.write() as conn:
        current = account_for_change(conn, auth, user_id, session_key, now)
        pending = conn.execute("SELECT pending,expires FROM challenges WHERE token=?", (key,)).fetchone()
        if pending and pending["expires"] > now:
            secret = auth.decrypt(pending["pending"], user_id)
        else:
            secret = pyotp.random_base32()
            conn.execute("DELETE FROM challenges WHERE token=?", (key,))
            conn.execute(
                "INSERT INTO challenges(token,user_id,purpose,expires,pending) VALUES(?,?,?,?,?)",
                (
                    key,
                    user_id,
                    "settings_totp",
                    now + auth.config.challenge_life,
                    auth.encrypt(secret, user_id),
                ),
            )
    return totp_setup(secret, current["name"])


@router.post("/auth/totp/setup/confirm")
def settings_totp_confirm(
    body: TotpSetupConfirm, request: Request, response: Response, user: Annotated[object, Depends(write_user)]
):
    auth = request.app.state.auth
    user_id = user["id"]
    raw = auth.get_cookie(request, "session")
    auth.limit("totp", user_id)
    now = int(time.time())
    with auth.db.write() as conn:
        account = account_for_change(conn, auth, user_id, digest(raw), now)
        verify_current_totp(auth, account, body.current_code, now)
        row = auth.find_challenge(conn, auth.signed("settings_totp", raw), ("settings_totp",), now)
        if row["user_id"] != user_id:
            raise Problem(401, "challenge_expired")
        if row["attempts"] >= auth.config.rates["totp"][0]:
            raise Problem(
                429, "challenge_exhausted", headers={"Retry-After": str(max(1, row["expires"] - now))}
            )
        conn.execute("UPDATE challenges SET attempts=attempts+1 WHERE token=?", (row["token"],))
        step = totp_step(auth, user_id, row["pending"], body.code, now)
        if step >= 0:
            conn.execute(
                "UPDATE users SET secret=?,last_step=?,must_enroll=0 WHERE id=?",
                (row["pending"], step, user_id),
            )
            clear_access(conn, user_id)
            result = auth.issue_session(conn, response, account, now)
            result["recovery_codes"] = issue_recovery(conn, user_id)
            return result
    raise Problem(401, "invalid_code")


@router.post("/auth/recovery/reissue")
def reissue_recovery(
    body: Code, request: Request, response: Response, user: Annotated[object, Depends(write_user)]
):
    auth = request.app.state.auth
    user_id = user["id"]
    raw = auth.get_cookie(request, "session")
    auth.limit("totp", user_id)
    now = int(time.time())
    with auth.db.write() as conn:
        account = account_for_change(conn, auth, user_id, digest(raw), now)
        if not account["secret"]:
            raise Problem(409, "totp_required")
        step = verify_current_totp(auth, account, body.code, now)
        conn.execute("UPDATE users SET last_step=? WHERE id=?", (step, user_id))
        clear_access(conn, user_id)
        result = auth.issue_session(conn, response, account, now)
        result["recovery_codes"] = issue_recovery(conn, user_id)
        return result


@router.post("/auth/logout")
def logout(request: Request, response: Response):
    auth = request.app.state.auth
    auth.session(request, writing=True)
    raw = auth.get_cookie(request, "session")
    with auth.db.write() as conn:
        conn.execute("DELETE FROM sessions WHERE token=?", (digest(raw),))
    auth.remove_cookie(response, "session")
    return {"stage": "login"}


@router.get("/me")
def me(request: Request, user: Annotated[object, Depends(read_user)]):
    auth = request.app.state.auth
    return {
        "username": user["display"],
        "role": user["role"],
        "totp_enabled": bool(user["totp_enabled"]),
        "csrf": auth.signed("session", auth.get_cookie(request, "session")),
        "progress_save_interval_ms": auth.config.save_interval,
    }
