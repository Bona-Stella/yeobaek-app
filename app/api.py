import json
import re
import sqlite3
import time
import unicodedata
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import Field

from .auth import Strict, read_user, require_admin, write_user
from .db import Problem
from .library import load_file

router = APIRouter(prefix="/api/v1")
Offset = Annotated[int, Query(ge=0, le=1_000_000)]
Limit = Annotated[int, Query(ge=1, le=100)]
Id = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]
ReadUser = Annotated[sqlite3.Row, Depends(read_user)]
WriteUser = Annotated[sqlite3.Row, Depends(write_user)]
FONT_SIGNATURES = {
    ".woff2": (b"wOF2", "font/woff2"),
    ".woff": (b"wOFF", "font/woff"),
    ".otf": (b"OTTO", "font/otf"),
    ".ttf": (b"\0\x01\0\0", "font/ttf"),
}


def found(row, code):
    if row is None:
        raise Problem(404, code)
    return row


MANUAL_READING_STATE = False


def novel_payload(row):
    value = dict(row)
    value.update(json.loads(value.pop("metadata")))
    value["cover"] = bool(value["cover"])
    value["favorite"] = bool(value["favorite"])
    value["hidden"] = bool(value["hidden"])
    value["manual_enabled"] = MANUAL_READING_STATE
    value.pop("added", None)
    resume_path = value.pop("resume_path")
    value["resume_filename"] = resume_path.rsplit("/", 1)[-1] if resume_path is not None else None
    return value


MANUAL_STATUS = "s.status" if MANUAL_READING_STATE else "NULL"
NOVEL_COLUMNS = f"""
    n.id,n.title,n.metadata,n.cover,n.rowid added,
    COALESCE(s.favorite,0) favorite,COALESCE(s.hidden,0) hidden,{MANUAL_STATUS} manual_state,
    COALESCE({MANUAL_STATUS}, CASE
      WHEN NOT EXISTS(SELECT 1 FROM chapters c WHERE c.novel_id=n.id AND c.available AND
        NOT EXISTS(SELECT 1 FROM progress done WHERE done.user_id=?1 AND done.chapter_id=c.id
          AND done.completed_at IS NOT NULL)) THEN 'finished'
      WHEN r.chapter_id IS NOT NULL OR EXISTS(SELECT 1 FROM chapters c JOIN progress seen ON seen.chapter_id=c.id
        WHERE c.novel_id=n.id AND seen.user_id=?1) THEN 'reading'
      ELSE 'unread' END) reading_state,
    (SELECT COALESCE(SUM(CASE WHEN pr.completed_at IS NOT NULL THEN 100.0
      ELSE COALESCE(pr.progress_pct,0) END),0) / MAX(COUNT(*),1) FROM chapters c
      LEFT JOIN progress pr ON pr.chapter_id=c.id AND pr.user_id=?1
      WHERE c.novel_id=n.id AND c.available) work_pct,
    (SELECT COUNT(*) FROM chapters c WHERE c.novel_id=n.id AND c.available) chapter_count,
    r.chapter_id resume_chapter_id,COALESCE(r.revision,0) revision,r.updated_at,
    rc.title resume_title,rc.position resume_position,rc.path resume_path,
    rc.available resume_available,p.progress_pct,p.completed_at
"""
NOVEL_JOINS = """
    LEFT JOIN shelf_state s ON s.novel_id=n.id AND s.user_id=?1
    LEFT JOIN resume r ON r.novel_id=n.id AND r.user_id=?1
    LEFT JOIN chapters rc ON rc.id=r.chapter_id
    LEFT JOIN progress p ON p.chapter_id=r.chapter_id AND p.user_id=r.user_id
"""


CATEGORY_SQL = "json_extract(n.metadata, '$.category')"


def search_text(value):
    return unicodedata.normalize("NFKC", value or "").casefold().strip()


@router.get("/novels")
def novels(
    request: Request,
    user: ReadUser,
    offset: Offset = 0,
    limit: Limit = 100,
    recent: bool = False,
    include_shelf: bool = False,
    reading: Literal["all", "reading", "unread", "paused", "finished"] = "all",
    sort: Literal["title", "recent", "added"] = "title",
    favorites: bool = False,
    q: Annotated[str, Query(max_length=160)] = "",
    category: Annotated[str, Query(max_length=32)] = "",
):
    db = request.app.state.db
    order = {"title": "title COLLATE NOCASE,id", "recent": "updated_at DESC,id", "added": "added DESC"}[sort]
    order = "updated_at DESC,id" if recent else "favorite DESC," + order
    selection = []
    if favorites:
        selection.append("favorite=1")
    if reading != "all":
        selection.append("reading_state=?")
    where = "WHERE " + " AND ".join(selection) if selection else ""
    filters = ["n.available"]
    params = [user["id"]]
    if recent:
        filters.append("r.updated_at IS NOT NULL AND COALESCE(s.hidden,0)=0")
    if category:
        filters.append(f"{CATEGORY_SQL}=?")
        params.append(unicodedata.normalize("NFKC", category).strip())
    if query := search_text(q):
        filters.append(
            "(instr(reader_search(n.title),?)>0 OR "
            "instr(reader_search(json_extract(n.metadata, '$.author')),?)>0)"
        )
        params.extend((query, query))
    active = " AND ".join(filters)
    if reading != "all":
        params.append(reading)
    with db.read() as conn:
        if include_shelf:
            conn.execute("BEGIN")
        conn.create_function("reader_search", 1, search_text, deterministic=True)
        rows = conn.execute(
            f"SELECT * FROM (SELECT {NOVEL_COLUMNS} FROM novels n {NOVEL_JOINS} WHERE {active}) {where} "
            f"ORDER BY {order} LIMIT ? OFFSET ?",
            (*params, limit + 1, offset),
        ).fetchall()
        result = {
            "items": [novel_payload(row) for row in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None,
        }
        if include_shelf:
            latest = conn.execute(
                "SELECT id,status,warnings FROM scans ORDER BY finished_at DESC,rowid DESC LIMIT 1"
            ).fetchone()
            result["shelf"] = category_summary(conn) | {
                "manual_enabled": MANUAL_READING_STATE,
                "revision": json.loads(latest["warnings"]).get("revision", latest["id"])
                if latest and latest["status"] == "ok"
                else None
            }
        return result


def category_summary(conn):
    rows = conn.execute(
        f"SELECT {CATEGORY_SQL} AS category, COUNT(*) AS total FROM novels n "
        "WHERE n.available GROUP BY 1 ORDER BY 1"
    ).fetchall()
    return {
        "items": [row["category"] for row in rows if row["category"] is not None],
        "total": sum(row["total"] for row in rows),
    }


@router.get("/novels/categories")
def novel_categories(request: Request, _user: ReadUser):
    with request.app.state.db.read() as conn:
        return category_summary(conn)


@router.get("/novels/{novel_id}")
def novel(novel_id: Id, request: Request, user: ReadUser):
    with request.app.state.db.read() as conn:
        row = conn.execute(
            f"SELECT {NOVEL_COLUMNS}, (SELECT id FROM chapters WHERE novel_id=n.id AND available "
            "ORDER BY position LIMIT 1) AS first_chapter_id, EXISTS(SELECT 1 FROM chapters c "
            "JOIN progress saved ON saved.chapter_id=c.id AND saved.user_id=?1 "
            "WHERE c.novel_id=n.id) AS has_progress "
            f"FROM novels n {NOVEL_JOINS} WHERE n.id=? AND n.available",
            (user["id"], novel_id),
        ).fetchone()
    return novel_payload(found(row, "novel_unavailable"))


class ShelfChange(Strict):
    favorite: bool | None = None
    hidden: bool | None = None
    status: Literal["auto", "paused", "finished"] | None = None


@router.patch("/novels/{novel_id}/shelf", status_code=204)
def change_shelf(novel_id: Id, body: ShelfChange, request: Request, user: WriteUser):
    if not MANUAL_READING_STATE and body.status not in (None, "auto"):
        raise Problem(422, "manual_status_disabled")
    with request.app.state.db.write() as conn:
        found(
            conn.execute("SELECT id FROM novels WHERE id=? AND available", (novel_id,)).fetchone(),
            "novel_unavailable",
        )
        conn.execute(
            "INSERT OR IGNORE INTO shelf_state(user_id,novel_id) VALUES(?,?)", (user["id"], novel_id)
        )
        conn.execute(
            "UPDATE shelf_state SET favorite=COALESCE(?,favorite),hidden=COALESCE(?,hidden),"
            "status=NULLIF(COALESCE(?,status),'auto') WHERE user_id=? AND novel_id=?",
            (body.favorite, body.hidden, body.status, user["id"], novel_id),
        )
    return Response(status_code=204)


@router.get("/novels/{novel_id}/jump")
def jump_chapter(
    novel_id: Id, request: Request, _user: ReadUser, episode: Annotated[int, Query(ge=1, le=2**31)]
):
    with request.app.state.db.read() as conn:
        row = conn.execute(
            "SELECT c.id FROM chapters c JOIN novels n ON n.id=c.novel_id "
            "WHERE n.id=? AND c.position=? AND c.available AND n.available",
            (novel_id, episode - 1),
        ).fetchone()
    return dict(found(row, "chapter_unavailable"))


@router.get("/novels/{novel_id}/bookmarks")
def bookmarks(novel_id: Id, request: Request, user: ReadUser):
    with request.app.state.db.read() as conn:
        rows = conn.execute(
            "SELECT b.id,b.chapter_id,b.content_version,b.offset_utf16,b.progress_pct,c.position,c.available "
            "FROM bookmarks b JOIN chapters c ON b.chapter_id=c.id "
            "WHERE b.user_id=? AND c.novel_id=? ORDER BY c.position,b.offset_utf16",
            (user["id"], novel_id),
        )
        return {"items": [dict(row) for row in rows]}


class Bookmark(Strict):
    content_version: str = Field(min_length=1, max_length=128)
    offset_utf16: int = Field(ge=0, le=67108864)


@router.post("/chapters/{chapter_id}/bookmarks", status_code=204)
def add_bookmark(chapter_id: Id, body: Bookmark, request: Request, user: WriteUser):
    info = get_chapter(request, chapter_id)
    text = request.app.state.library.text(info["path"])
    if text.version != body.content_version:
        raise Problem(409, "content_changed")
    text.anchor(body.offset_utf16)
    with request.app.state.db.write() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO bookmarks VALUES(?,?,?,?,?,?,?)",
            (
                uuid.uuid4().hex,
                user["id"],
                chapter_id,
                text.version,
                body.offset_utf16,
                body.offset_utf16 * 100 / max(1, text.length),
                time.time(),
            ),
        )
    return Response(status_code=204)


@router.delete("/bookmarks/{bookmark_id}", status_code=204)
def delete_bookmark(bookmark_id: Id, request: Request, user: WriteUser):
    with request.app.state.db.write() as conn:
        conn.execute("DELETE FROM bookmarks WHERE id=? AND user_id=?", (bookmark_id, user["id"]))
    return Response(status_code=204)


@router.delete("/novels/{novel_id}/reading-progress", status_code=204)
def reset_novel_reading(novel_id: Id, request: Request, user: WriteUser):
    user_id = user["id"]
    with request.app.state.db.write() as conn:
        found(
            conn.execute("SELECT id FROM novels WHERE id=? AND available", (novel_id,)).fetchone(),
            "novel_unavailable",
        )
        conn.execute(
            "INSERT INTO novel_reading_epochs VALUES(?,?,1) ON CONFLICT(user_id,novel_id) "
            "DO UPDATE SET epoch=epoch+1",
            (user_id, novel_id),
        )
        conn.execute(
            "DELETE FROM progress WHERE user_id=? AND chapter_id IN (SELECT id FROM chapters WHERE novel_id=?)",
            (user_id, novel_id),
        )
        conn.execute(
            "UPDATE shelf_state SET status=NULL, hidden=0 WHERE user_id=? AND novel_id=?", (user_id, novel_id)
        )
        conn.execute("DELETE FROM resume WHERE user_id=? AND novel_id=?", (user_id, novel_id))
    return Response(status_code=204)


@router.delete("/reading-progress", status_code=204)
def reset_all_reading(request: Request, user: WriteUser):
    user_id = user["id"]
    with request.app.state.db.write() as conn:
        conn.execute(
            "INSERT INTO reading_epochs VALUES(?,1) ON CONFLICT(id) DO UPDATE SET reading_epoch=reading_epoch+1",
            (user_id,),
        )
        conn.execute("DELETE FROM novel_reading_epochs WHERE user_id=?", (user_id,))
        conn.execute("DELETE FROM progress WHERE user_id=?", (user_id,))
        conn.execute("UPDATE shelf_state SET status=NULL, hidden=0 WHERE user_id=?", (user_id,))
        conn.execute("DELETE FROM resume WHERE user_id=?", (user_id,))
    return Response(status_code=204)


@router.get("/novels/{novel_id}/chapters")
def chapters(
    novel_id: Id,
    request: Request,
    user: ReadUser,
    offset: Offset = 0,
    limit: Limit = 100,
    sort: Literal["asc", "desc"] = "asc",
    number: Annotated[int | None, Query(ge=0, le=999_999_999)] = None,
):
    order = "c.position DESC,c.available DESC,c.id" if sort == "desc" else "c.position,c.available DESC,c.id"
    visible = """
        FROM chapters c LEFT JOIN progress p ON p.chapter_id=c.id AND p.user_id=?
        WHERE c.novel_id=? AND (c.available OR p.chapter_id IS NOT NULL)
    """
    params = (user["id"], novel_id)
    target = None
    with request.app.state.db.read() as conn:
        conn.execute("BEGIN")
        found(
            conn.execute("SELECT id FROM novels WHERE id=? AND available", (novel_id,)).fetchone(),
            "novel_unavailable",
        )
        total = conn.execute("SELECT COUNT(*) " + visible, params).fetchone()[0]
        if number is not None:
            target = conn.execute(
                f"SELECT id,idx FROM (SELECT c.id,c.number,c.available, "
                f"ROW_NUMBER() OVER (ORDER BY {order})-1 AS idx {visible}) "
                "WHERE number=? AND available ORDER BY idx LIMIT 1",
                (*params, number),
            ).fetchone()
            if target:
                offset = target["idx"] // limit * limit
        rows = conn.execute(
            f"""
            SELECT c.id,c.title,c.path,c.number,c.position,c.available,c.warning,
                p.progress_pct,p.completed_at,p.updated_at
            {visible} ORDER BY {order} LIMIT ? OFFSET ?
            """,
            (*params, limit, offset),
        ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["filename"] = item.pop("path").rsplit("/", 1)[-1]
        items.append(item)
    return {
        "items": items,
        "total": total,
        "offset": offset,
        "target_id": target["id"] if target else None,
        "next_offset": offset + limit if offset + limit < total else None,
    }


@router.get("/novels/{novel_id}/cover")
def cover(novel_id: Id, request: Request, _user: ReadUser):
    with request.app.state.db.read() as conn:
        row = conn.execute(
            "SELECT cover FROM novels WHERE id=? AND available AND cover IS NOT NULL", (novel_id,)
        ).fetchone()
    path = found(row, "cover_unavailable")["cover"]
    return Response(request.app.state.library.cover(path), media_type="image/jpeg")


def get_chapter(request, chapter_id):
    with request.app.state.db.read() as conn:
        row = conn.execute(
            """
            SELECT c.id,c.novel_id,c.path,c.title,c.number,c.position,c.warning,n.title novel_title,
              (SELECT COUNT(*) FROM chapters WHERE novel_id=c.novel_id AND available) chapter_count,
              (SELECT id FROM chapters WHERE novel_id=c.novel_id AND available AND position<c.position
               ORDER BY position DESC LIMIT 1) prev_id,
              (SELECT id FROM chapters WHERE novel_id=c.novel_id AND available AND position>c.position
               ORDER BY position LIMIT 1) next_id,
              (SELECT size FROM chapters WHERE novel_id=c.novel_id AND available AND position>c.position
               ORDER BY position LIMIT 1) next_size
            FROM chapters c JOIN novels n ON n.id=c.novel_id
            WHERE c.id=? AND c.available AND n.available
            """,
            (chapter_id,),
        ).fetchone()
    return dict(found(row, "chapter_unavailable"))


@router.get("/chapters/{chapter_id}")
def chapter(chapter_id: Id, request: Request, _user: ReadUser):
    info = get_chapter(request, chapter_id)
    return chapter_payload(info, request.app.state.library.text(info["path"]))


def chapter_payload(info, text):
    path = info.pop("path")
    return info | {
        "filename": path.rsplit("/", 1)[-1],
        "content_version": text.version,
        "length": text.length,
    }


@router.get("/chapters/{chapter_id}/content")
def content(
    chapter_id: Id,
    request: Request,
    _user: ReadUser,
    start: Annotated[int, Query(ge=0, le=67108864)] = 0,
    limit: Annotated[int, Query(ge=1, le=1048576)] = 262144,
    include_chapter: bool = False,
):
    info = get_chapter(request, chapter_id)
    text = request.app.state.library.text(info["path"])
    chunk = text.chunk(start, min(request.app.state.config.max_chunk, limit))
    if include_chapter:
        chunk["chapter"] = chapter_payload(info, text)
    return chunk


class ReadingWrite(Strict):
    reading_epoch: str = Field(default="0:0", pattern=r"^[0-9]+:[0-9]+$", max_length=39)


class Anchor(ReadingWrite):
    content_version: str = Field(pattern=r"^[0-9a-f]{64}$")
    offset_utf16: int = Field(ge=0, le=67108864)
    paragraph_index: int = Field(default=0, ge=0, le=67108864)
    paragraph_offset_utf16: int = Field(default=0, ge=0, le=67108864)
    context_before: str = Field(default="", max_length=64)
    context_after: str = Field(default="", max_length=64)
    expected_chapter_revision: int = Field(ge=0, le=2**53 - 1)
    expected_novel_revision: int = Field(ge=0, le=2**53 - 1)
    activate: bool = True


class Completion(ReadingWrite):
    completed: bool
    expected_chapter_revision: int = Field(ge=0, le=2**53 - 1)


def progress_data(conn, user, chapter_id):
    row = conn.execute(
        "SELECT c.available,c.novel_id,p.content_version,p.offset_utf16,p.paragraph_index,"
        "p.paragraph_offset_utf16,p.context_before,p.context_after,p.progress_pct,p.completed_at,"
        "COALESCE(p.revision,0) chapter_revision,COALESCE(r.revision,0) novel_revision,"
        "r.chapter_id resume_chapter_id,p.updated_at,"
        "COALESCE(e.reading_epoch,0) || ':' || COALESCE(epoch.epoch,0) reading_epoch "
        "FROM chapters c CROSS JOIN (SELECT ? AS id) u LEFT JOIN reading_epochs e ON e.id=u.id "
        "LEFT JOIN progress p ON c.id=p.chapter_id AND p.user_id=u.id "
        "LEFT JOIN resume r ON c.novel_id=r.novel_id AND r.user_id=u.id "
        "LEFT JOIN novel_reading_epochs epoch ON epoch.user_id=u.id AND epoch.novel_id=c.novel_id "
        "WHERE c.id=?",
        (user, chapter_id),
    ).fetchone()
    return dict(found(row, "chapter_unavailable"))


@router.get("/progress/{chapter_id}")
def get_progress(chapter_id: Id, request: Request, user: ReadUser):
    with request.app.state.db.read() as conn:
        return progress_data(conn, user["id"], chapter_id)


@router.put("/progress/{chapter_id}")
def update_progress(chapter_id: Id, body: Anchor, request: Request, user: WriteUser):
    state = request.app.state
    chapter = get_chapter(request, chapter_id)
    text = state.library.text(chapter["path"])
    if body.content_version != text.version:
        raise Problem(409, "content_changed", data={"content_version": text.version})
    line, col, before, after = text.anchor(body.offset_utf16)
    pct = body.offset_utf16 / text.length * 100 if text.length else 0.0
    now = int(time.time())
    user_id = user["id"]
    with state.db.write() as conn:
        current = progress_data(conn, user_id, chapter_id)
        if not current["available"]:
            raise Problem(404, "chapter_unavailable")
        if current["reading_epoch"] != body.reading_epoch:
            raise Problem(409, "reading_reset")
        if (
            current["chapter_revision"] != body.expected_chapter_revision
            or current["novel_revision"] != body.expected_novel_revision
        ):
            raise Problem(409, "progress_conflict", data=current)
        conn.execute(
            """
            INSERT INTO progress VALUES(?,?,?,?,?,?,?,?,?,?,NULL,?)
            ON CONFLICT(user_id,chapter_id) DO UPDATE SET
             content_version=excluded.content_version,offset_utf16=excluded.offset_utf16,
             paragraph_index=excluded.paragraph_index,paragraph_offset_utf16=excluded.paragraph_offset_utf16,
             context_before=excluded.context_before,context_after=excluded.context_after,
             progress_pct=excluded.progress_pct,revision=excluded.revision,updated_at=excluded.updated_at
            """,
            (
                user_id,
                chapter_id,
                text.version,
                body.offset_utf16,
                line,
                col,
                before,
                after,
                pct,
                current["chapter_revision"] + 1,
                now,
            ),
        )
        if body.activate:
            conn.execute(
                """
                INSERT INTO resume VALUES(?,?,?,?,?) ON CONFLICT(user_id,novel_id) DO UPDATE SET
                chapter_id=excluded.chapter_id,revision=excluded.revision,updated_at=excluded.updated_at
                """,
                (user_id, chapter["novel_id"], chapter_id, current["novel_revision"] + 1, time.time()),
            )
        return progress_data(conn, user_id, chapter_id)


@router.post("/progress/{chapter_id}/completion")
def completion(chapter_id: Id, body: Completion, request: Request, user: WriteUser):
    now = int(time.time())
    db = request.app.state.db
    with db.write() as conn:
        current = progress_data(conn, user["id"], chapter_id)
        if not current["available"]:
            raise Problem(404, "chapter_unavailable")
        if current["reading_epoch"] != body.reading_epoch:
            raise Problem(409, "reading_reset")
        if current["chapter_revision"] != body.expected_chapter_revision:
            raise Problem(409, "progress_conflict", data=current)
        if bool(current["completed_at"]) != body.completed:
            conn.execute(
                """
                INSERT INTO progress(user_id,chapter_id,completed_at,revision,updated_at) VALUES(?,?,?,?,?)
                ON CONFLICT(user_id,chapter_id) DO UPDATE SET
                completed_at=excluded.completed_at,revision=excluded.revision,updated_at=excluded.updated_at
                """,
                (
                    user["id"],
                    chapter_id,
                    now if body.completed else None,
                    current["chapter_revision"] + 1,
                    now,
                ),
            )
        return progress_data(conn, user["id"], chapter_id)


class ReaderSettings(Strict):
    font: Literal["serif", "sans", "custom"] = "serif"
    font_size: int = Field(default=19, ge=14, le=36)
    line_height: float = Field(default=1.55, ge=1.2, le=2.5, allow_inf_nan=False)
    letter_spacing: float = Field(default=0.3, ge=-0.5, le=3, allow_inf_nan=False)
    padding: int | None = Field(default=None, ge=8, le=64)
    vertical_padding: int | None = Field(default=None, ge=0, le=64)
    theme: Literal["dark", "light", "black"] = "dark"
    mode: Literal["auto", "scroll", "single", "double"] = "auto"
    animation: bool = True
    turn_effect: Literal["flip", "curl"] = "flip"
    duration: int = Field(default=250, ge=100, le=500)
    auto_next: bool = Field(default=False, exclude=True)
    bubbles: bool = True
    tails: bool = True


class SettingsUpdate(Strict):
    settings: ReaderSettings
    expected_revision: int = Field(ge=0, le=2**53 - 1)


def load_settings(conn, user_id):
    row = conn.execute("SELECT body,revision FROM settings WHERE user_id=?", (user_id,)).fetchone()
    return {
        "settings": (
            ReaderSettings.model_validate_json(row["body"]).model_dump()
            if row
            else ReaderSettings().model_dump()
        ),
        "revision": row["revision"] if row else 0,
    }


@router.get("/settings")
def settings(request: Request, user: ReadUser):
    with request.app.state.db.read() as conn:
        return load_settings(conn, user["id"])


@router.put("/settings")
def save_settings(body: SettingsUpdate, request: Request, user: WriteUser):
    with request.app.state.db.write() as conn:
        current = load_settings(conn, user["id"])
        if current["revision"] != body.expected_revision:
            raise Problem(409, "settings_conflict", data=current)
        revision = current["revision"] + 1
        conn.execute(
            """
            INSERT INTO settings VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET
            body=excluded.body,revision=excluded.revision,updated_at=excluded.updated_at
            """,
            (user["id"], body.settings.model_dump_json(), revision, int(time.time())),
        )
    return {"settings": body.settings, "revision": revision}


@router.get("/admin/library/status")
def admin_scan_status(request: Request, user: ReadUser):
    require_admin(user)
    return scan_status(request, user, None)


@router.get("/library/status")
def scan_status(
    request: Request, _user: ReadUser, scan_id: str | None = Query(None, pattern=r"^[0-9a-f]{32}$")
):
    state = request.app.state
    with state.db.read() as conn:
        row = conn.execute("SELECT * FROM scans ORDER BY finished_at DESC,rowid DESC LIMIT 1").fetchone()
        completed = conn.execute("SELECT * FROM scans WHERE id=?", (scan_id,)).fetchone() if scan_id else None
    latest = dict(row) if row else None
    if latest:
        latest["warnings"] = json.loads(latest["warnings"])
        if latest["status"] == "ok":
            latest["revision"] = latest["warnings"].pop("revision", latest["id"])
    return {
        "scanning": state.library.scanning.locked() or state.library.due is not None,
        "ready": state.library.ready,
        "latest": latest,
        "requested_status": completed["status"] if completed else None,
    }


@router.post("/admin/library/rescan", status_code=202)
def admin_rescan(request: Request):
    state = request.app.state
    user = state.auth.session(request, writing=True)
    require_admin(user)
    return request_scan(state, user)


@router.post("/library/rescan", status_code=202)
def rescan(request: Request):
    state = request.app.state
    user = state.auth.session(request, writing=True)
    return request_scan(state, user)


def request_scan(state, user):
    state.auth.limit("scan", user["id"])
    state.auth.limit("scan", "shared-library")
    return {"status": "accepted", "scan_id": state.library.schedule()}


@router.get("/custom/custom.css")
def custom_css(request: Request, _user: ReadUser):
    try:
        body = load_file(request.app.state.config.custom, "custom.css", 256 << 10).decode("utf-8-sig")
    except (Problem, UnicodeError):
        body = ""
    return Response(body, media_type="text/css")


@router.get("/custom/fonts/{filename}")
def custom_font(filename: str, request: Request, _user: ReadUser):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}\.(woff2?|otf|ttf)", filename):
        raise Problem(404, "font_unavailable")
    signature, mime = FONT_SIGNATURES["." + filename.rsplit(".", 1)[1]]
    body = load_file(request.app.state.config.custom, f"fonts/{filename}", 8 << 20)
    if not body.startswith(signature):
        raise Problem(404, "font_unavailable")
    return Response(body, media_type=mime)
