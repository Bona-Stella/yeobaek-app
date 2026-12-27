import hashlib
import json
import logging
import os
import sqlite3
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from anyio import fail_after
from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException

from . import api, auth, storage
from .config import Config
from .db import Database, Problem
from .library import Library

ROOT = Path(__file__).parent
log = logging.getLogger("uvicorn.error")
templates = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape())
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; "
    "frame-ancestors 'none'; form-action 'self'"
)


class RequestGuard:
    def __init__(self, app, config):
        self.app, self.config = app, config

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = uuid.uuid4().hex
        headers = Headers(scope=scope)
        path = scope["path"]

        async def secure_send(message):
            if message["type"] == "http.response.start":
                meta = MutableHeaders(scope=message)
                meta["Content-Security-Policy"] = CSP
                meta["X-Content-Type-Options"] = "nosniff"
                meta["Referrer-Policy"] = "same-origin"
                meta["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
                meta["X-Request-ID"] = request_id
                if self.config.secure:
                    meta["Strict-Transport-Security"] = "max-age=31536000"
                if not path.startswith("/static/"):
                    meta["Cache-Control"] = "no-store"
                    meta.add_vary_header("Cookie")
                elif path.endswith((".js", ".css")):
                    meta["Cache-Control"] = "no-cache"
                if message["status"] >= 500:
                    log.warning("request_error id=%s status=%d", request_id, message["status"])
            await send(message)

        async def reject(status, code):
            await JSONResponse({"error": code}, status)(scope, receive, secure_send)

        hosts = headers.getlist("host")
        health_host = hosts and hosts[0] == f"127.0.0.1:{self.config.port}"
        if len(hosts) != 1 or (
            hosts[0] != self.config.host and not (health_host and path in {"/healthz", "/readyz"})
        ):
            await reject(400, "invalid_host")
            return
        if scope["method"] in ("POST", "PUT", "PATCH", "DELETE"):
            password_action = path in ("/api/v1/auth/login", "/api/v1/auth/password")
            if password_action or path.startswith(("/api/v1/auth/totp/", "/api/v1/auth/recovery/")):
                auth_state = scope["app"].state.auth
                bucket = "login-ip" if password_action else "totp-ip"
                try:
                    await run_in_threadpool(auth_state.limit, bucket, auth_state.ip(Request(scope)))
                except Problem as error:
                    await JSONResponse({"error": error.code}, error.status, headers=error.headers)(
                        scope, receive, secure_send
                    )
                    return
            body = bytearray()
            try:
                with fail_after(10):
                    while True:
                        message = await receive()
                        if message["type"] != "http.request":
                            return
                        payload = message.get("body", b"")
                        if len(body) + len(payload) > self.config.max_json:
                            await reject(413, "request_too_large")
                            return
                        body.extend(payload)
                        if not message.get("more_body"):
                            break
            except TimeoutError:
                await reject(408, "request_timeout")
                return
            if body and headers.get("content-type", "").split(";")[0].lower() != "application/json":
                await reject(415, "json_required")
                return
            if body:
                try:
                    json.loads(body.decode("utf-8"))
                except (ValueError, RecursionError):
                    await reject(400, "invalid_json")
                    return
            delivered = False

            async def buffered():
                nonlocal delivered
                if delivered:
                    return await receive()
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}

            await self.app(scope, buffered, secure_send)
        else:
            await self.app(scope, receive, secure_send)


def create_app(config=None):
    config = config or Config()
    db = Database(config.data)
    library = Library(config, db)

    def startup(app):
        os.umask(0o077)
        key = storage.verify_auth(config.data)
        storage.verify_reader(config.data)
        app.state.auth = auth.Auth(config, Database(config.data, "auth"), key)
        library.maintenance = app.state.auth.expire
        library.start()

    @asynccontextmanager
    async def lifespan(app):
        await run_in_threadpool(startup, app)
        try:
            yield
        finally:
            await run_in_threadpool(library.stop)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    app.state.config, app.state.db, app.state.library = config, db, library
    app.add_middleware(RequestGuard, config=config)
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
    app.include_router(auth.router)
    app.include_router(api.router)

    @app.exception_handler(Problem)
    def handle_problem(_request, error):
        payload = {"error": error.code}
        if error.data is not None:
            payload["data"] = error.data
        return JSONResponse(payload, error.status, headers=error.headers)

    @app.exception_handler(RequestValidationError)
    def validation(_request, _error):
        return JSONResponse({"error": "invalid_input"}, 422)

    @app.exception_handler(HTTPException)
    async def http_error(request, error):
        if request.url.path.startswith("/api/"):
            return JSONResponse(
                {"error": "not_found" if error.status_code == 404 else "request_rejected"},
                error.status_code,
                headers=error.headers,
            )
        return await http_exception_handler(request, error)

    @app.exception_handler(sqlite3.Error)
    def db_error(_request, _error):
        return JSONResponse({"error": "storage_unavailable"}, 503)

    @app.get("/healthz")
    def health():
        return {"ok": True}

    @app.get("/readyz")
    def ready():
        try:
            key = storage.verify_auth(config.data, full=False)
            storage.verify_reader(config.data, full=False)
            ready = library.ready and hashlib.sha256(key).digest() == app.state.auth.key_fingerprint
        except (sqlite3.Error, OSError, storage.StorageError):
            ready = False
        return JSONResponse({"ok": ready}, 200 if ready else 503)

    @app.get("/login")
    def login(request: Request):
        try:
            app.state.auth.session(request)
        except Problem:
            return HTMLResponse(templates.get_template("login.html").render())
        return RedirectResponse("/", 303)

    @app.get("/")
    @app.get("/settings")
    @app.get("/admin/users")
    @app.get("/novels/{item}")
    @app.get("/read/{item}")
    def shell(request: Request, item: str = ""):
        try:
            user = app.state.auth.session(request)
        except Problem:
            if request.url.path in ("/settings", "/admin/users") or (
                item
                and request.url.path.rsplit("/", 1)[-1] == item
                and len(item) == 32
                and all(ch in "0123456789abcdef" for ch in item)
            ):
                return RedirectResponse(f"/login?next={request.url.path}", 303)
            return RedirectResponse("/login", 303)
        status = 403 if request.url.path == "/admin/users" and user["role"] != "admin" else 200
        return HTMLResponse(templates.get_template("reader.html").render(), status)

    return app
