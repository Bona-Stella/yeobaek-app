import bisect
import hashlib
import io
import json
import logging
import os
import re
import sqlite3
import stat
import threading
import time
import unicodedata
import uuid
import warnings
from array import array
from collections import Counter, OrderedDict, defaultdict
from contextlib import ExitStack, contextmanager

import regex
from PIL import Image
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from .db import Problem

log = logging.getLogger("uvicorn.error")
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
IMAGE_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
COVERS = ("cover.jpg", "cover.jpeg", "cover.png", "cover.webp")
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp")
QUOTES = dict(zip("“‘\"'「『", "”’\"'」』", strict=True))
DIGITS = re.compile(r"([0-9]+)")
CHAPTER = re.compile(
    r"(?<![0-9])(?:제\s*)?([0-9]{1,9})\s*(?:화|회)|"
    r"(?:episode|chapter)[\s_-]*([0-9]{1,9})(?![0-9])",
    re.IGNORECASE,
)
GRAPHEME = regex.compile(r"\X")


def natural(value):
    return tuple(
        (1, int(part)) if part.isascii() and part.isdigit() and len(part) < 128 else (0, part.casefold())
        for part in DIGITS.split(value)
    )


def chapter_number(title):
    match = CHAPTER.search(title)
    if match:
        return int(match.group(1) or match.group(2))
    match = re.match(r"([0-9]{1,9})(?![0-9])", title) or re.search(r"(?<![0-9])([0-9]{1,9})\s*$", title)
    return int(match.group(1)) if match else None


def chapter_group(title, number):
    if number is not None:
        return 1
    if title.strip().startswith("프롤로그"):
        return 0
    if title.strip().startswith(("외전", "에필로그")):
        return 3
    return 2


def fingerprint(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def dir_at(root, name=None):
    with ExitStack() as stack:
        fd = os.open(root, DIR_FLAGS)
        stack.callback(os.close, fd)
        if name is not None:
            fd = os.open(name, DIR_FLAGS, dir_fd=fd)
            stack.callback(os.close, fd)
        yield fd


@contextmanager
def open_file(root, path, limit):
    parts = path.split("/")
    if len(parts) > 2 or any(p in ("", ".", "..") or "\x00" in p or "\\" in p for p in parts):
        raise Problem(404, "file_unavailable")
    try:
        with dir_at(root, parts[0] if len(parts) == 2 else None) as directory:
            fd = os.open(parts[-1], FILE_FLAGS, dir_fd=directory)
            with os.fdopen(fd, "rb") as source:
                initial = os.fstat(fd)
                if not stat.S_ISREG(initial.st_mode):
                    raise Problem(404, "file_unavailable")
                if initial.st_size > limit:
                    raise Problem(413, "file_too_large")
                yield source, fingerprint(initial)
    except (OSError, UnicodeError):
        raise Problem(404, "file_unavailable") from None


def file_bytes(source, initial, limit):
    data = source.read(limit + 1)
    if len(data) > limit:
        raise Problem(413, "file_too_large")
    if fingerprint(os.fstat(source.fileno())) != initial or len(data) != initial[2]:
        raise Problem(409, "file_changed")
    return data


def load_file(root, path, limit):
    with open_file(root, path, limit) as (source, initial):
        return file_bytes(source, initial, limit)


def decode(data):
    try:
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            value = data.decode("utf-16")
        else:
            try:
                value = data.decode("utf-8-sig")
            except UnicodeError:
                if data.startswith(b"\xef\xbb\xbf"):
                    raise
                value = data.decode("cp949")
    except UnicodeError:
        raise Problem(422, "invalid_encoding") from None
    return value.replace("\r\n", "\n").replace("\r", "\n")


def dialogue(line):
    value = line.strip()
    return len(value) >= 2 and QUOTES.get(value[0]) == value[-1] and value[-1] not in value[1:-1]


class Text:
    def __init__(self, value):
        self.value = value
        self.version = hashlib.sha256(value.encode("utf-8")).hexdigest()
        self.astral = (
            array("I", (i for i, char in enumerate(value) if ord(char) > 65535))
            if not value.isascii()
            else ()
        )
        self.length = len(value) + len(self.astral)
        self.lines = array("I", [0])
        self.lines.extend(m.end() for m in re.finditer("\n", value))
        # Store only the code points that cannot start a grapheme. Typical Korean text is mostly singletons.
        self.joined = array("I")
        self.long_dialogues = {}
        if not value.isascii():
            for match in GRAPHEME.finditer(value):
                if match.end() - match.start() > 1:
                    self.joined.extend(range(match.start() + 1, match.end()))

    def weight(self):
        return (
            self.value.__sizeof__()
            + self.lines.__sizeof__()
            + self.joined.__sizeof__()
            + self.astral.__sizeof__()
        )

    def utf16(self, index):
        return index + bisect.bisect_left(self.astral, index)

    def index(self, offset):
        return bisect.bisect_right(range(len(self.value) + 1), offset, key=self.utf16) - 1

    def boundary(self, offset, *, forward=False):
        index = self.index(offset)
        if forward and self.utf16(index) < offset:
            index += 1
        position = bisect.bisect_left(self.joined, index)
        while position < len(self.joined) and self.joined[position] == index:
            index += 1 if forward else -1
            position += 1 if forward else -1
            if position < 0:
                break
        return index

    def chunk(self, start, limit):
        if not 0 <= start <= self.length:
            raise Problem(416, "range_not_satisfiable")
        first = self.boundary(start)
        last = self.boundary(min(self.length, start + limit))
        if first == last and first < len(self.value):
            last = self.boundary(self.utf16(first + 1), forward=True)
            if self.utf16(last) - self.utf16(first) > limit:
                raise Problem(422, "grapheme_too_large")
        result = []
        line_index = bisect.bisect_right(self.lines, first) - 1
        count = 0
        while line_index < len(self.lines) and self.lines[line_index] <= last:
            line_start = self.lines[line_index]
            next_line = (
                self.lines[line_index + 1] if line_index + 1 < len(self.lines) else len(self.value) + 1
            )
            line_end = next_line - 1
            left, right = max(first, line_start), min(last, line_end)
            if left == last and last != len(self.value):
                break
            if left <= right:
                if line_end - line_start > 8192:
                    if line_index not in self.long_dialogues:
                        self.long_dialogues[line_index] = dialogue(self.value[line_start:line_end])
                    is_dialogue = self.long_dialogues[line_index]
                else:
                    is_dialogue = dialogue(self.value[line_start:line_end])
                result.append(
                    {
                        "paragraph_index": line_index,
                        "line_start": self.utf16(line_start),
                        "start": self.utf16(left),
                        "end": self.utf16(right),
                        "text": self.value[left:right],
                        "dialogue": is_dialogue,
                        "line_end": right == line_end,
                        "newline": next_line <= last,
                    }
                )
            line_index += 1
            count += 1
            if count == 4096 and next_line < last:
                last = next_line
                break
        end = self.utf16(last)
        return {
            "start": self.utf16(first),
            "end": end,
            "length": self.length,
            "next_start": end if end < self.length else None,
            "content_version": self.version,
            "lines": result,
        }

    def anchor(self, offset):
        if not 0 <= offset <= self.length:
            raise Problem(422, "invalid_offset")
        index = self.boundary(offset)
        if self.utf16(index) != offset:
            raise Problem(422, "invalid_offset")
        line = bisect.bisect_right(self.lines, index) - 1
        before = self.boundary(max(offset - 64, 0), forward=True)
        after = self.boundary(min(offset + 64, self.length))
        return line, offset - self.utf16(self.lines[line]), self.value[before:index], self.value[index:after]


class Events(FileSystemEventHandler):
    def __init__(self, notify):
        self.notify = notify

    def on_any_event(self, event):
        if event.event_type in {"created", "deleted", "modified", "moved"}:
            self.notify()


class Library:
    def __init__(self, config, db):
        self.config = config
        self.db = db
        self.scanning = threading.Lock()
        self.signal = threading.Condition()
        self.due = None
        self.pending_scan = None
        self.stopping = False
        self.thread = None
        self.observer = None
        self.ready = False
        self.root_id = None
        self.cache = OrderedDict()
        self.cache_lock = threading.Lock()
        self.io_slots = threading.BoundedSemaphore(2)

    def schedule(self, delay=0):
        with self.signal:
            due = time.monotonic() + delay
            if self.due is None:
                self.pending_scan = uuid.uuid4().hex
            if self.due is None or due < self.due:
                self.due = due
                self.signal.notify()
            return self.pending_scan

    def start(self):
        if self.config.scan_start:
            self.schedule()
        else:
            try:
                with dir_at(self.config.library):
                    self.ready = True
            except OSError:
                pass
        self.thread = threading.Thread(target=self.worker, name="library-scan", daemon=True)
        self.thread.start()
        if self.config.watch:
            try:
                observer = Observer()
                observer.schedule(
                    Events(lambda: self.schedule(self.config.debounce)),
                    str(self.config.library),
                    recursive=True,
                )
                observer.start()
                self.observer = observer
            except OSError:
                log.warning("library_watch_unavailable periodic_scan_active=true")

    def stop(self):
        if self.observer:
            self.observer.stop()
            self.observer.join()
        with self.signal:
            self.stopping = True
            self.signal.notify()
        if self.thread:
            self.thread.join()

    def worker(self):
        next_scan = time.monotonic() + self.config.scan_interval
        while True:
            with self.signal:
                due = min(next_scan, self.due) if self.due is not None else next_scan
                delay = due - time.monotonic()
                if self.stopping:
                    break
                if delay > 0:
                    self.signal.wait(delay)
                    continue
                run_id = None
                if self.due is not None and self.due <= next_scan:
                    run_id = self.pending_scan
                    self.due = self.pending_scan = None
            try:
                self.scan(run_id, blocking=True)
            except (sqlite3.Error, OSError):
                log.error("library_scan_failed")
            next_scan = time.monotonic() + self.config.scan_interval

    def entries(self, fd):
        with os.scandir(fd) as entries:
            result = []
            for item in entries:
                if item.name.startswith((".", "~")) or "\\" in item.name:
                    continue
                try:
                    item.name.encode("utf-8")
                except UnicodeError:
                    continue
                try:
                    result.append((item.name, item.stat(follow_symlinks=False)))
                except FileNotFoundError:
                    continue
            return result

    def metadata(self, name):
        try:
            parsed = json.loads(load_file(self.config.library, f"{name}/metadata.json", 16 << 10))
        except (Problem, ValueError, RecursionError):
            return {}
        if not isinstance(parsed, dict):
            return {}
        clean = {}
        lengths = {
            "title": 160,
            "author": 160,
            "description": 2000,
            "status": 160,
            "category": 32,
            "cover": 255,
        }
        for key, limit in lengths.items():
            value = parsed.get(key)
            if isinstance(value, str) and value.strip() and len(value) <= limit:
                try:
                    value.encode("utf-8")
                except UnicodeError:
                    continue
                clean[key] = value.strip()
        if "category" in clean:
            category = unicodedata.normalize("NFKC", clean["category"]).strip()
            if category and len(category) <= 32:
                clean["category"] = category
            else:
                del clean["category"]
        return clean

    def select_cover(self, directory, entries, preferred):
        files = sorted(
            (
                name
                for name, info in entries
                if stat.S_ISREG(info.st_mode) and name.lower().endswith(IMAGE_SUFFIXES)
            ),
            key=lambda name: (natural(name), name),
        )
        # A preferred name must match a directly indexed file. Metadata cannot supply a path or URL.
        priority = sorted(
            files, key=lambda name: 0 if name == preferred else 1 if name.casefold() in COVERS else 2
        )
        for name in priority:
            path = f"{directory}/{name}"
            try:
                with open_file(self.config.library, path, self.config.max_cover) as (source, _):
                    header = source.read(12)
            except Problem:
                continue
            if (
                header.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n"))
                or header.startswith(b"RIFF")
                and header[8:12] == b"WEBP"
            ):
                return path
        return None

    def snapshot(self):
        result = []
        nested = 0
        with dir_at(self.config.library) as root:
            root_info = fingerprint(os.fstat(root))
            identity = root_info[:2]
            if self.root_id is not None and self.root_id != identity:
                raise OSError("Library mount changed")
            for name, info in self.entries(root):
                if stat.S_ISREG(info.st_mode) and name.lower().endswith(".txt"):
                    result.append((name, name[:-4], {}, None, [(name, info)]))
                elif stat.S_ISDIR(info.st_mode):
                    with dir_at(self.config.library, name) as fd:
                        folder_info = fingerprint(os.fstat(fd))
                        if folder_info[:2] != fingerprint(info)[:2]:
                            raise OSError("Work folder changed during scan")
                        entries = self.entries(fd)
                        files = [
                            (f"{name}/{entry}", meta)
                            for entry, meta in entries
                            if stat.S_ISREG(meta.st_mode) and entry.lower().endswith(".txt")
                        ]
                        nested += sum(stat.S_ISDIR(meta.st_mode) for _, meta in entries)
                        if files:
                            metadata = self.metadata(name)
                            cover = self.select_cover(name, entries, metadata.pop("cover", None))
                            result.append((name, metadata.get("title", name), metadata, cover, files))
                        if folder_info != fingerprint(os.fstat(fd)):
                            raise OSError("Work folder changed during scan")
            if root_info != fingerprint(os.fstat(root)):
                raise OSError("Library changed during scan")
            with dir_at(self.config.library) as current:
                if identity != fingerprint(os.fstat(current))[:2]:
                    raise OSError("Library mount changed during scan")
            self.root_id = identity
        return result, nested

    def renamed_chapters(self, works):
        # Only compare new paths with missing chapters that have a saved text version.
        # Read files before acquiring the SQLite write lock.
        files = {path: info for *_, group in works for path, info in group}
        with self.db.read() as conn:
            known = {row["path"] for row in conn.execute("SELECT path FROM chapters")}
            new = files.keys() - known
            if not new or not known - files.keys():
                return []
            rows = conn.execute("""
                SELECT c.path,c.novel_id,c.size,MIN(v.content_version) AS version
                FROM chapters c JOIN (
                  SELECT chapter_id,content_version FROM progress WHERE content_version IS NOT NULL
                  UNION ALL SELECT chapter_id,content_version FROM bookmarks
                ) v ON c.id=v.chapter_id
                GROUP BY c.id HAVING COUNT(DISTINCT v.content_version)=1
            """).fetchall()
        missing = defaultdict(list)
        sizes = set()
        for row in rows:
            if row["path"] not in files:
                folder = row["path"].rpartition("/")[0]
                sizes.add((folder, row["size"]))
                missing[folder, row["version"]].append(row)
        matches = defaultdict(list)
        for path in new:
            folder = path.rpartition("/")[0]
            if (folder, files[path].st_size) not in sizes:
                continue
            try:
                with open_file(self.config.library, path, self.config.max_txt) as (source, stamp):
                    if stamp != fingerprint(files[path]):
                        continue
                    value = decode(file_bytes(source, stamp, self.config.max_txt))
            except Problem:
                continue
            version = hashlib.sha256(value.encode("utf-8")).hexdigest()
            matches[folder, version].append(path)
        return [
            (rows[0], matches[key][0])
            for key, rows in missing.items()
            if len(rows) == 1 and len(matches[key]) == 1
        ]

    def scan(self, run_id=None, *, blocking=False):
        if not self.scanning.acquire(blocking=blocking):
            return None
        run_id = run_id or uuid.uuid4().hex
        start = int(time.time())
        try:
            try:
                try:
                    works, nested = self.snapshot()
                except OSError:
                    works, nested = self.snapshot()
            except OSError:
                counts = {"root_unavailable": 1}
                status, novel_count, chapter_count = "failed", 0, 0
            else:
                counts = Counter(nested=nested)
                chapter_count = sum(len(files) for _, _, _, _, files in works)
                status, novel_count = "ok", len(works)
                renames = self.renamed_chapters(works)
            with self.db.write() as conn:
                revision = run_id
                if status == "ok":
                    changes = conn.total_changes
                    for old, path in renames:
                        if "/" not in path:
                            conn.execute("UPDATE novels SET path=? WHERE id=?", (path, old["novel_id"]))
                        conn.execute("UPDATE chapters SET path=? WHERE path=?", (path, old["path"]))
                    counts.update(self.update_index(conn, works))
                    if conn.total_changes == changes:
                        previous = conn.execute(
                            "SELECT id,json_extract(warnings,'$.revision') AS revision FROM scans "
                            "WHERE status='ok' ORDER BY finished_at DESC,rowid DESC LIMIT 1"
                        ).fetchone()
                        if previous:
                            revision = previous["revision"] or previous["id"]
                details = dict(counts)
                if status == "ok":
                    details["revision"] = revision
                conn.execute(
                    "INSERT INTO scans VALUES(?,?,?,?,?,?,?)",
                    (
                        run_id,
                        start,
                        int(time.time()),
                        status,
                        novel_count,
                        chapter_count,
                        json.dumps(details),
                    ),
                )
                conn.execute(
                    "DELETE FROM scans WHERE id IN "
                    "(SELECT id FROM scans ORDER BY finished_at DESC, rowid DESC LIMIT -1 OFFSET 30)"
                )
                now = int(time.time())
                conn.execute(
                    "DELETE FROM sessions WHERE expires<=? OR last_seen<=?",
                    (now, now - self.config.session_idle),
                )
                conn.execute("DELETE FROM challenges WHERE expires<=?", (now,))
                conn.execute("DELETE FROM rates WHERE expires<=?", (now,))
            self.ready = status == "ok"
            log.info("library_scan status=%s novels=%d chapters=%d", status, novel_count, chapter_count)
            return status
        finally:
            self.scanning.release()

    def update_index(self, conn, works):
        novel_paths = {path for path, _, _, _, _ in works}
        chapter_paths = {path for _, _, _, _, files in works for path, _ in files}
        for table, paths in (("novels", novel_paths), ("chapters", chapter_paths)):
            missing = [
                (row["path"],)
                for row in conn.execute(f"SELECT path FROM {table} WHERE available")
                if row["path"] not in paths
            ]
            conn.executemany(f"UPDATE {table} SET available=0 WHERE path=?", missing)
        counts = Counter()
        for path, title, metadata, cover, files in works:
            conn.execute(
                "INSERT INTO novels VALUES(?,?,?,?,?,1) ON CONFLICT(path) DO UPDATE "
                "SET title=excluded.title,metadata=excluded.metadata,cover=excluded.cover,available=1 "
                "WHERE NOT available OR novels.title IS NOT excluded.title OR novels.metadata IS NOT excluded.metadata "
                "OR novels.cover IS NOT excluded.cover",
                (uuid.uuid4().hex, path, title, json.dumps(metadata), cover),
            )
            novel_id = conn.execute("SELECT id FROM novels WHERE path=?", (path,)).fetchone()["id"]
            counts.update(self.index_chapters(conn, novel_id, files))
        return counts

    def index_chapters(self, conn, novel_id, files):
        chapter_info = []
        for path, info in files:
            title = path.rsplit("/", 1)[-1][:-4]
            chapter_info.append((path, title, chapter_number(title), info))
        chapter_info.sort(
            key=lambda item: (
                chapter_group(item[1], item[2]),
                item[2] if item[2] is not None else 0,
                natural(item[1]),
                item[0],
            )
        )
        numbers = Counter(number for _, _, number, _ in chapter_info if number is not None)
        counts = Counter()
        last = None
        for position, (path, title, number, info) in enumerate(chapter_info):
            warnings_for_chapter = []
            if number is None and chapter_group(title, number) == 2:
                warnings_for_chapter.append("unrecognized_number")
            if number is not None:
                if numbers[number] > 1:
                    warnings_for_chapter.append("duplicate_number")
                if last is not None and number > last + 1:
                    warnings_for_chapter.append("gap_before")
                last = number
            if info.st_size > self.config.max_txt:
                warnings_for_chapter.append("file_too_large")
            counts.update(warnings_for_chapter)
            conn.execute(
                "INSERT INTO chapters VALUES(?,?,?,?,?,?,?,?,1,?) ON CONFLICT(path) DO UPDATE SET "
                "novel_id=excluded.novel_id,title=excluded.title,number=excluded.number,"
                "position=excluded.position,size=excluded.size,mtime=excluded.mtime,available=1,"
                "warning=excluded.warning WHERE NOT available OR chapters.novel_id IS NOT excluded.novel_id "
                "OR chapters.position IS NOT excluded.position OR chapters.size IS NOT excluded.size "
                "OR chapters.mtime IS NOT excluded.mtime OR chapters.warning IS NOT excluded.warning "
                "OR chapters.title IS NOT excluded.title OR chapters.number IS NOT excluded.number",
                (
                    uuid.uuid4().hex,
                    novel_id,
                    path,
                    title,
                    number,
                    position,
                    info.st_size,
                    info.st_mtime_ns,
                    ",".join(warnings_for_chapter),
                ),
            )
        return counts

    def text(self, path):
        if not self.io_slots.acquire(blocking=False):
            raise Problem(503, "library_busy", headers={"Retry-After": "1"})
        try:
            with open_file(self.config.library, path, self.config.max_txt) as (source, initial):
                with self.cache_lock:
                    if initial in self.cache:
                        self.cache.move_to_end(initial)
                        return self.cache[initial]
                text = Text(decode(file_bytes(source, initial, self.config.max_txt)))
            with self.cache_lock:
                self.cache[initial] = text
                self.cache.move_to_end(initial)
                while self.cache and (
                    len(self.cache) > 8 or sum(item.weight() for item in self.cache.values()) > 32 << 20
                ):
                    self.cache.popitem(last=False)
            return text
        finally:
            self.io_slots.release()

    def cover(self, path):
        if not self.io_slots.acquire(blocking=False):
            raise Problem(503, "library_busy", headers={"Retry-After": "1"})
        try:
            raw = load_file(self.config.library, path, self.config.max_cover)
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(raw), formats=list(IMAGE_TYPES)) as image:
                    if image.width * image.height > 12_000_000:
                        raise Problem(404, "cover_unavailable")
                    image.thumbnail((640, 900))
                    clean = Image.new("RGB", image.size, "#202020")
                    rgba = image.convert("RGBA")
                    clean.paste(rgba, mask=rgba.getchannel("A"))
                    output = io.BytesIO()
                    clean.save(output, "JPEG", quality=85)
            return output.getvalue()
        except (OSError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning):
            raise Problem(404, "cover_unavailable") from None
        finally:
            self.io_slots.release()
