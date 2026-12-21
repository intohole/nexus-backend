from __future__ import annotations

from nexus.storage import atomic_write_bytes, atomic_write_text, read_jsonl, write_jsonl


def test_atomic_write_text_roundtrip(tmp_path):
    target = tmp_path / "a" / "b.txt"
    atomic_write_text(target, "你好\nworld")
    assert target.read_text(encoding="utf-8") == "你好\nworld"


def test_atomic_write_bytes_roundtrip(tmp_path):
    target = tmp_path / "x.bin"
    atomic_write_bytes(target, b"\x00\x01\xfe")
    assert target.read_bytes() == b"\x00\x01\xfe"


def test_write_read_jsonl_roundtrip(tmp_path):
    target = tmp_path / "led.jsonl"
    rows = [{"a": 1}, {"b": "中文"}]
    write_jsonl(target, rows)
    assert read_jsonl(target) == rows


def test_read_jsonl_tail_and_bad_lines(tmp_path):
    target = tmp_path / "led.jsonl"
    target.write_text('{"i":0}\n{bad}\n{"i":2}\n\n{"i":3}\n', encoding="utf-8")
    assert read_jsonl(target) == [{"i": 0}, {"i": 2}, {"i": 3}]
    assert read_jsonl(target, 2) == [{"i": 3}]


def test_read_jsonl_missing_file(tmp_path):
    assert read_jsonl(tmp_path / "nope.jsonl") == []


def test_atomic_write_leaves_no_tmp_on_success(tmp_path):
    target = tmp_path / "f.txt"
    atomic_write_text(target, "x")
    assert [p.name for p in tmp_path.iterdir()] == ["f.txt"]
