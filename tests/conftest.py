import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import Config

PASSWORD = "synthetic reader passphrase"


@pytest.fixture
def auth_clock(monkeypatch):
    clock = SimpleNamespace(now=int(time.time()) // 30 * 30 + 10)
    monkeypatch.setattr("app.auth.time", SimpleNamespace(time=lambda: clock.now))
    return clock


def demo_books(root: Path):
    book = root / "달빛 도서관"
    book.mkdir()
    for chapter in range(1, 15):
        text = [
            f"문장 {chapter}-{index:03d}. 달빛 아래 창문을 열었다. 별이 천천히 움직였다."
            for index in range(185 if chapter == 2 else 55)
        ]
        text[3] = "  「이 말은 그대로 보존됩니다.」  "
        text[4] = '<img onerror="example"> & literal 👩🏽‍💻'
        text[5] = "“" + ("긴 대사와 이모지 👨‍👩‍👧‍👦가 페이지 바깥으로 넘치지 않습니다. " * 55) + "”"
        (book / f"{chapter}.txt").write_text("\n".join(text) + "\n", encoding="utf-8")
    (root / "한 줄.txt").write_text("합성 테스트 소설.\n", encoding="utf-8")


@pytest.fixture
def paths(tmp_path):
    library, custom = tmp_path / "novels", tmp_path / "custom"
    library.mkdir()
    custom.mkdir()
    return {"DATA_PATH": str(tmp_path / "data"), "LIBRARY_PATH": str(library), "CUSTOM_PATH": str(custom)}


@pytest.fixture
def config(paths):
    return Config(
        paths | {"PUBLIC_ORIGIN": "https://reader.test", "SCAN_ON_STARTUP": "false", "WATCH_LIBRARY": "false"}
    )
