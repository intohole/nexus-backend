from __future__ import annotations

import json
import time

import pytest

import nexus.llm_trace as t


@pytest.fixture()
def trace_root(tmp_path):
    t.configure(root=tmp_path, scope_field="scope", retention_days=7,
                max_file_bytes=t.MAX_FILE_BYTES, field_cap_chars=t.FIELD_CAP_CHARS)
    t.set_scope(0)
    yield tmp_path
    t._root = None
    t._request_id_provider = None
    t.configure(scope_field="scope", retention_days=t.RETENTION_DAYS,
                max_file_bytes=t.MAX_FILE_BYTES, field_cap_chars=t.FIELD_CAP_CHARS)
    t.set_scope(0)


def _read_all(root):
    rows = []
    for day in sorted(root.iterdir()):
        if not day.is_dir():
            continue
        for file in sorted(day.glob("*.jsonl")):
            for line in file.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rows.append(json.loads(line))
    return rows


def test_record_and_read(trace_root):
    t.set_scope(7)
    t.record("c", "json", "t", prompt="你好", system="sys", data={"a": 1})
    rows = t.read_traces(7)
    assert len(rows) == 1
    row = rows[0]
    assert row["scope"] == 7 and row["prompt"] == "你好" and row["system"] == "sys"
    assert row["data"] == '{"a": 1}' and row["caller"] == "c"


def test_scope_bucket_and_file(trace_root):
    with t.trace_scope(42):
        t.record("x", "json", "t", prompt="hello")
    t.record("x", "json", "t", prompt="outside")
    entries = _read_all(trace_root)
    assert sorted(e["scope"] for e in entries) == [0, 42]
    day = entries[0]["ts"][:10].replace("-", "")
    assert (trace_root / day / "42.jsonl").exists()
    assert (trace_root / day / "na.jsonl").exists()


def test_error_goes_to_err_file(trace_root):
    t.set_scope(9)
    t.record("c", "json", "t", prompt="q", error="RuntimeError: boom")
    day = time.strftime("%Y%m%d")
    assert (trace_root / day / "9.err.jsonl").exists()
    rows = t.read_traces(9, errors_only=True)
    assert rows and "RuntimeError" in str(rows[0]["error"])


def test_tail_lines(trace_root):
    t.set_scope(3)
    for i in range(5):
        t.record("c", "json", "t", prompt=f"p{i}")
    tail = t.tail_lines(3, 2)
    assert len(tail) == 2
    assert json.loads(tail[-1])["prompt"] == "p4"


def test_tail_lines_multi_day_returns_newest(trace_root):
    older = trace_root / "20260101"
    older.mkdir()
    newer = trace_root / "20260102"
    newer.mkdir()
    (older / "3.jsonl").write_text('{"p":"old"}\n{"p":"old2"}\n', encoding="utf-8")
    (newer / "3.jsonl").write_text('{"p":"new"}\n', encoding="utf-8")
    tail = t.tail_lines(3, 2)
    assert json.loads(tail[-1])["p"] == "new"


def test_image_meta_no_payload(trace_root):
    data_url = "data:image/png;base64," + "AQID" * 8
    t.set_scope(1)
    t.record("c", "vision", "vision", prompt="看图", images=[data_url])
    dump = json.dumps(_read_all(trace_root), ensure_ascii=False)
    meta = _read_all(trace_root)[0]["images"][0]
    assert meta["kind"] == "data" and meta["mime"] == "image/png" and meta["bytes"] == 24
    assert "data:" not in dump


def test_overflow_cap_rotates(trace_root):
    t.configure(root=trace_root, max_file_bytes=200)
    t.set_scope(5)
    for _ in range(50):
        t.record("c", "json", "t", prompt="x" * 300)
    assert 0 < len(_read_all(trace_root)) < 50


def test_sweep_removes_expired(trace_root):
    old = trace_root / "20240101"
    old.mkdir(parents=True)
    (old / "1.jsonl").write_text("{}", encoding="utf-8")
    fresh = trace_root / time.strftime("%Y%m%d")
    fresh.mkdir(parents=True)
    assert t.sweep(retention_days=7) == 1
    assert not old.exists() and fresh.exists()


def test_request_id_attached_via_provider(trace_root):
    t.configure(root=trace_root, request_id_provider=lambda: "rid-abc")
    t.set_scope(1)
    t.record("c", "json", "t", prompt="p")
    assert t.read_traces(1)[0]["request_id"] == "rid-abc"


def test_request_id_from_nexus_context(trace_root):
    from nexus.context import set_request_context

    set_request_context(request_id="ctx-9")
    try:
        t.set_scope(2)
        t.record("c", "json", "t", prompt="p")
        assert t.read_traces(2)[0]["request_id"] == "ctx-9"
    finally:
        set_request_context(request_id="")


def test_no_request_id_when_absent(trace_root):
    from nexus.context import set_request_context

    set_request_context(request_id="")
    t.set_scope(4)
    t.record("c", "json", "t", prompt="p")
    assert "request_id" not in t.read_traces(4)[0]
