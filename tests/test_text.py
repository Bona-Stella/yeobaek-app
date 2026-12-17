import os

import pytest

from app.db import Problem
from app.library import Text, chapter_number, decode, dialogue, load_file


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp949", "utf16be"])
def test_strict_encoding(encoding):
    source = "  한글.\r\n\r  「대사」  \r"
    raw = b"\xfe\xff" + source.encode("utf-16be") if encoding == "utf16be" else source.encode(encoding)
    assert decode(raw) == "  한글.\n\n  「대사」  \n"


def test_invalid_and_file_permissions(tmp_path):
    with pytest.raises(Problem, match="invalid_encoding"):
        decode(b"\xff")
    target = tmp_path / "text.txt"
    target.write_bytes(b"test")
    assert load_file(tmp_path, target.name, 4) == b"test"
    with pytest.raises(Problem, match="file_too_large"):
        load_file(tmp_path, target.name, 3)
    (tmp_path / "link.txt").symlink_to(target)
    (tmp_path / "link-dir").symlink_to(tmp_path)
    os.mkfifo(tmp_path / "pipe.txt")
    for bad in ("link.txt", "link-dir/text.txt", "pipe.txt", ".", "story/../text.txt"):
        with pytest.raises(Problem, match="file_unavailable"):
            load_file(tmp_path, bad, 4)


def test_text_chunks_and_anchors():
    data = Text("가👩🏽‍💻나\n\n  「한글을 🎉 포함한 대사」  \ne\u0301\n")
    restored = []
    start = 0
    while start is not None:
        chunk = data.chunk(start, 12)
        for line in chunk["lines"]:
            restored.append(line["text"] + ("\n" if line["newline"] else ""))
            if line["paragraph_index"] == 2:
                assert line["dialogue"]
        start = chunk["next_start"]
    assert "".join(restored) == data.value
    assert data.length == len(data.value.encode("utf-16-le")) // 2
    assert data.anchor(8)[1] == 8
    with pytest.raises(Problem, match="invalid_offset"):
        data.anchor(2)
    assert data.anchor(data.length)[:2] == (4, 0)


@pytest.mark.parametrize("opening,closing", tuple(zip("“‘\"'「『", "”’\"'」』", strict=True)))
def test_dialogue(opening, closing):
    assert dialogue("  " + opening + "대사" + closing + "  ")
    assert not dialogue("본문 " + opening + "대사" + closing)
    assert not dialogue(opening + "대사")
    assert not dialogue(opening + "대사" + closing + " 지문")


@pytest.mark.parametrize(
    ("name", "number"),
    [
        ("작품명 12화 - 제목", 12),
        ("0003", 3),
        ("Episode-105", 105),
        ("Chapter 11", 11),
        ("제4화", 4),
        ("프롤로그", None),
    ],
)
def test_sort_numbers(name, number):
    assert chapter_number(name) == number
