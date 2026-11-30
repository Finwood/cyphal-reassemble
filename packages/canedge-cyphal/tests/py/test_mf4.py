from __future__ import annotations

import logging
import os
import re
from pathlib import Path

import pyarrow as pa
import pytest
from canedge_cyphal import mf4 as mf4_mod
from canedge_cyphal.log import NOTICE, TRACE
from canedge_cyphal.mf4 import (
    FRAME_SCHEMA,
    CANedgeFile,
    choose_newest,
    convert_one,
    convert_tree,
    should_convert,
)


def _touch(path: Path, mtime: float, payload: bytes = b"x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    os.utime(path, (mtime, mtime))


def _table() -> pa.Table:
    return pa.table(
        {
            "channel": ["CAN1"],
            "timestamp": pa.array(
                [1_700_000_000_000_000], type=pa.timestamp("us", tz="UTC")
            ),
            "id": pa.array([1], type=pa.uint32()),
            "dlc": pa.array([1], type=pa.uint8()),
            "ide": [True],
            "rtr": [False],
            "err": [False],
            "edl": [False],
            "brs": [False],
            "esi": [False],
            "tx": [False],
            "data": [b"\x00"],
        },
        schema=FRAME_SCHEMA,
    )


def test_choose_newest_keeps_the_latest_upload_per_split(tmp_path: Path):
    older = tmp_path / "ABCD" / "00000007" / "00000001-00000010.MF4"
    newer = tmp_path / "ABCD" / "00000007" / "00000001-00000020.MF4"
    other = tmp_path / "ABCD" / "00000007" / "00000002-00000010.MF4"
    for path in (older, newer, other):
        _touch(path, 1)
    chosen = {
        (item.split, item.path.name) for item in choose_newest([older, newer, other])
    }
    assert chosen == {(1, "00000001-00000020.MF4"), (2, "00000002-00000010.MF4")}


def test_should_convert_respects_mtime_and_error_marker(tmp_path: Path):
    source = tmp_path / "00000001-00000020.MF4"
    dest = tmp_path / "out.parquet"
    _touch(source, 10)
    assert should_convert(source, dest) is True
    _touch(dest, 11)
    assert should_convert(source, dest) is False
    _touch(source, 12)
    assert should_convert(source, dest) is True
    marker = source.with_name(source.name + ".error")
    _touch(marker, 20)
    _touch(source, 12)
    assert should_convert(source, dest) is False
    _touch(source, 21)
    assert should_convert(source, dest) is True


def test_convert_replaces_older_parquet_and_its_marker(tmp_path: Path):
    mf4 = tmp_path / "mf4" / "ABCD" / "00000007"
    old = mf4 / "00000001-00000010.MF4"
    new = mf4 / "00000001-00000020.MF4"
    _touch(old, 5)
    _touch(new, 15)
    old_marker = old.with_name(old.name + ".error")
    _touch(old_marker, 6)
    frames = tmp_path / "frames"
    old_parquet = (
        frames / "logger=ABCD" / "session=00000007" / "00000001-00000010.parquet"
    )
    _touch(old_parquet, 7)

    chosen = CANedgeFile.from_path(new)
    dest = frames / "logger=ABCD" / "session=00000007" / f"{chosen.path.stem}.parquet"

    failures = convert_one(
        chosen,
        dest,
        tmp_path / "mf4",
        read_mf4=lambda _path: _table(),
    )

    assert failures == 0
    assert not old_parquet.exists()
    assert not old_marker.exists()
    assert dest.is_file()
    assert not new.with_name(new.name + ".error").exists()


def test_unreadable_mf4_writes_a_marker_and_is_skipped_next_time(tmp_path: Path):
    source = tmp_path / "mf4" / "ABCD" / "00000007" / "00000001-00000020.MF4"
    _touch(source, 10)
    chosen = CANedgeFile.from_path(source)
    dest = (
        tmp_path
        / "frames"
        / "logger=ABCD"
        / "session=00000007"
        / f"{chosen.path.stem}.parquet"
    )

    def boom(_path: Path) -> pa.Table:
        raise RuntimeError("truncated")

    assert convert_one(chosen, dest, tmp_path / "mf4", read_mf4=boom) == 1
    marker = source.with_name(source.name + ".error")
    assert "stage: mf4" in marker.read_text()
    assert "hostname: " in marker.read_text()
    assert should_convert(source, dest) is False


def test_failed_newest_upload_keeps_older_parquet(tmp_path: Path):
    mf4 = tmp_path / "mf4" / "ABCD" / "00000007"
    older = mf4 / "00000001-00000010.MF4"
    newer = mf4 / "00000001-00000020.MF4"
    _touch(older, 5)
    _touch(newer, 15)
    frames = tmp_path / "frames"
    older_parquet = (
        frames / "logger=ABCD" / "session=00000007" / "00000001-00000010.parquet"
    )
    _touch(older_parquet, 7)

    chosen = CANedgeFile.from_path(newer)
    dest = frames / "logger=ABCD" / "session=00000007" / f"{chosen.path.stem}.parquet"

    def boom(_path: Path) -> pa.Table:
        raise RuntimeError("truncated")

    assert convert_one(chosen, dest, tmp_path / "mf4", read_mf4=boom) == 1
    assert older_parquet.exists()
    marker = newer.with_name(newer.name + ".error")
    assert marker.is_file()
    assert should_convert(newer, dest) is False
    assert older_parquet.exists()


def test_convert_tree_with_workers_returns_zero_on_empty_tree(tmp_path: Path, caplog):
    caplog.set_level(logging.INFO, logger="canedge_cyphal")
    assert convert_tree(tmp_path / "mf4", tmp_path / "frames", workers=1) == 0
    messages = [record.getMessage() for record in caplog.records]
    assert messages == ["no files to convert"]


def test_convert_tree_uses_a_thread_pool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    calls: list[int | None] = []

    class Recorder:
        def __init__(self, max_workers: int | None = None) -> None:
            calls.append(max_workers)

        def __enter__(self):
            return self

        def __exit__(self, *args: object) -> bool:
            return False

        def submit(self, fn: object, *args: object, **kwargs: object) -> object:
            class Future:
                def result(self) -> int:
                    return 0

            return Future()

    monkeypatch.setattr(mf4_mod, "ThreadPoolExecutor", Recorder)
    assert convert_tree(tmp_path / "mf4", tmp_path / "frames", workers=3) == 0
    assert calls == [3]


def _messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records]


def test_convert_one_logs_the_read_and_the_write(tmp_path: Path, caplog):
    source = tmp_path / "mf4" / "ABCD" / "00000007" / "00000001-00000020.MF4"
    _touch(source, 10)
    chosen = CANedgeFile.from_path(source)
    dest = (
        tmp_path
        / "frames"
        / "logger=ABCD"
        / "session=00000007"
        / f"{source.stem}.parquet"
    )
    caplog.set_level(logging.DEBUG, logger="canedge_cyphal")
    assert (
        convert_one(chosen, dest, tmp_path / "mf4", read_mf4=lambda _path: _table())
        == 0
    )
    text = "\n".join(_messages(caplog))
    assert "convert ABCD/00000007 read 00000001-00000020.MF4 (1 rows)" in text
    assert re.search(
        r"convert ABCD/00000007 wrote 00000001-00000020.parquet \(\d+\.\d MiB\)",
        text,
    )


def test_convert_one_logs_the_error_then_the_marker(tmp_path: Path, caplog):
    source = tmp_path / "mf4" / "ABCD" / "00000007" / "00000001-00000020.MF4"
    _touch(source, 10)
    chosen = CANedgeFile.from_path(source)
    dest = (
        tmp_path
        / "frames"
        / "logger=ABCD"
        / "session=00000007"
        / f"{source.stem}.parquet"
    )

    def boom(_path: Path) -> pa.Table:
        raise RuntimeError("CRC mismatch")

    caplog.set_level(logging.DEBUG, logger="canedge_cyphal")
    assert convert_one(chosen, dest, tmp_path / "mf4", read_mf4=boom) == 1
    errors = [rec for rec in caplog.records if rec.levelno == logging.ERROR]
    assert len(errors) == 1
    assert errors[0].exc_info is not None
    assert errors[0].getMessage() == (
        f"convert ABCD/00000007 {source.name} -> {dest} failed: CRC mismatch"
    )
    assert any(
        rec.levelno == logging.WARNING
        and rec.getMessage().startswith("wrote error marker ABCD/00000007 stage=mf4 ")
        for rec in caplog.records
    )
    assert "CRC mismatch" not in "\n".join(
        rec.getMessage() for rec in caplog.records if rec.levelno == logging.INFO
    )


def test_convert_tree_logs_two_sessions_and_skips(tmp_path: Path, caplog, monkeypatch):
    mf4 = tmp_path / "mf4"
    due_a = mf4 / "AAAA" / "00000001" / "00000001-00000010.MF4"
    due_b = mf4 / "BBBB" / "00000002" / "00000001-00000010.MF4"
    fresh = mf4 / "AAAA" / "00000001" / "00000002-00000010.MF4"
    blocked = mf4 / "CCCC" / "00000003" / "00000001-00000010.MF4"
    for path, mtime in ((due_a, 10), (due_b, 10), (fresh, 10), (blocked, 10)):
        _touch(path, mtime)
    frames = tmp_path / "frames"
    _touch(
        frames / "logger=AAAA" / "session=00000001" / "00000002-00000010.parquet",
        20,
    )
    _touch(blocked.with_name(blocked.name + ".error"), 20)
    monkeypatch.setattr(mf4_mod, "read_mf4_file", lambda _path: _table())
    caplog.set_level(TRACE, logger="canedge_cyphal")

    assert convert_tree(mf4, frames, workers=2) == 0

    text = _messages(caplog)
    assert "converting 2 MF4 files..." in text
    assert (
        "convert skip AAAA/00000001 00000002-00000010.MF4: 00000002-00000010.parquet is already newer"
        in text
    )
    assert any(
        rec.levelno == TRACE and "is already newer" in rec.getMessage()
        for rec in caplog.records
    )
    assert any(
        rec.levelno == TRACE
        and rec.getMessage().startswith(
            "convert skip CCCC/00000003 00000001-00000010.MF4: error marker is newer"
        )
        for rec in caplog.records
    )
    assert "AAAA/00000001 1 file" in "\n".join(text)
    assert "BBBB/00000002 1 file" in "\n".join(text)
    assert any(
        line.startswith("2 files (") and "converted in " in line for line in text
    )
    info = [rec.getMessage() for rec in caplog.records if rec.levelno == logging.INFO]
    assert sum(line.startswith("AAAA/00000001 ") for line in info) == 1
    assert sum(line.startswith("BBBB/00000002 ") for line in info) == 1
    notice = [rec.getMessage() for rec in caplog.records if rec.levelno == NOTICE]
    assert any(line.startswith("converting ") for line in notice)
    assert any(
        line.startswith("2 files (") and "converted in " in line for line in notice
    )
    assert not any(line.startswith(("AAAA/", "BBBB/", "CCCC/")) for line in notice)
