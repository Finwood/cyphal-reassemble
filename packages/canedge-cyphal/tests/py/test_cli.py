import json
import os
from pathlib import Path

from canedge_cyphal.cli import app
from typer.testing import CliRunner

# Rich highlights option names when TERM is a color terminal, which splits
# "--frames-dir" with ANSI codes. GitHub Actions sets that TERM.
runner = CliRunner(env={"NO_COLOR": "1", "TERM": "dumb"})


def _dirs(tmp_path: Path) -> list[str]:
    return [
        "--mf4-dir",
        str(tmp_path / "mf4"),
        "--frames-dir",
        str(tmp_path / "frames"),
        "--transfers-dir",
        str(tmp_path / "transfers"),
    ]


def test_empty_pipeline(tmp_path: Path) -> None:
    result = runner.invoke(app, _dirs(tmp_path))
    text = result.output + (result.stderr or "")
    assert result.exit_code == 0
    assert "nothing to do" not in text
    assert "no files to convert" in text
    assert "no sessions to reassemble" in text
    assert "converting " not in text
    assert "reassembling " not in text
    assert "converted in " not in text
    assert "reassembled in " not in text


def test_bad_channel_map_exits_before_convert(tmp_path: Path, monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise AssertionError("convert_tree should not run")

    monkeypatch.setattr("canedge_cyphal.cli.convert_tree", boom)
    path = tmp_path / "map.json"
    path.write_text(json.dumps({"a": ["CAN1"], "b": ["CAN1"]}))
    result = runner.invoke(app, [*_dirs(tmp_path), "-m", str(path)])
    assert result.exit_code == 2
    assert "more than once" in " ".join(result.output.replace("│", " ").split())


def test_skip_both_stages() -> None:
    result = runner.invoke(app, ["--skip-convert", "--skip-reassemble"])
    assert result.exit_code == 2
    assert "both" in result.output


def test_skip_convert(tmp_path: Path, monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise AssertionError("convert_tree should not run")

    monkeypatch.setattr("canedge_cyphal.cli.convert_tree", boom)
    result = runner.invoke(
        app,
        [
            "--skip-convert",
            "--frames-dir",
            str(tmp_path / "frames"),
            "--transfers-dir",
            str(tmp_path / "transfers"),
        ],
    )
    assert result.exit_code == 0


def test_missing_frames_dir() -> None:
    result = runner.invoke(app, ["--mf4-dir", "m", "--transfers-dir", "t"])
    assert result.exit_code == 2
    assert "frames-dir" in result.output
    assert "CANEDGE_CYPHAL_FRAMES_DIR" in result.output


def test_env_and_cli_override(tmp_path: Path, monkeypatch) -> None:
    seen: list[tuple[Path, int | None]] = []

    def fake(mf4_dir: Path, frames_dir: Path, workers: int | None = None) -> int:
        seen.append((mf4_dir, workers))
        return 0

    monkeypatch.setattr("canedge_cyphal.cli.convert_tree", fake)
    env = {
        "CANEDGE_CYPHAL_MF4_DIR": str(tmp_path / "from-env"),
        "CANEDGE_CYPHAL_FRAMES_DIR": str(tmp_path / "frames"),
        "CANEDGE_CYPHAL_WORKERS": "4",
    }
    result = runner.invoke(app, ["--skip-reassemble"], env=env)
    assert result.exit_code == 0
    assert seen[-1] == (tmp_path / "from-env", 4)

    result = runner.invoke(
        app,
        [
            "--skip-reassemble",
            "-c",
            str(tmp_path / "from-cli"),
            "-j",
            "1",
        ],
        env=env,
    )
    assert result.exit_code == 0
    assert seen[-1] == (tmp_path / "from-cli", 1)


def test_batch_size_and_memory_limit_env(tmp_path: Path, monkeypatch) -> None:
    frames = tmp_path / "frames" / "logger=A" / "session=00000001"
    frames.mkdir(parents=True)
    (frames / "x.parquet").touch()
    seen: list[tuple[int, str]] = []

    def fake_publish(*args, batch_size: int, memory_limit: str, **kwargs) -> None:
        seen.append((batch_size, memory_limit))

    monkeypatch.setattr("canedge_cyphal.reassemble.publish_session", fake_publish)
    env = {
        "CANEDGE_CYPHAL_BATCH_SIZE": "128",
        "CANEDGE_CYPHAL_MEMORY_LIMIT": "1GB",
    }
    args = [
        "--skip-convert",
        "-f",
        str(tmp_path / "frames"),
        "-t",
        str(tmp_path / "transfers"),
        "-l",
        "A",
        "-s",
        "1",
    ]
    result = runner.invoke(app, args, env=env)
    assert result.exit_code == 0
    assert seen[-1] == (128, "1GB")

    result = runner.invoke(
        app,
        [*args, "--batch-size", "64", "--memory-limit", "256MB"],
        env=env,
    )
    assert result.exit_code == 0
    assert seen[-1] == (64, "256MB")


def test_workers_must_be_positive(tmp_path: Path) -> None:
    result = runner.invoke(app, [*_dirs(tmp_path), "--workers", "0"])
    assert result.exit_code == 2
    assert "workers" in result.output


def test_convert_failure_still_reassembles(tmp_path: Path, monkeypatch) -> None:
    frames = tmp_path / "frames" / "logger=A" / "session=00000001"
    frames.mkdir(parents=True)
    (frames / "x.parquet").touch()
    order: list[str] = []

    def fake_convert(*args, **kwargs) -> int:
        order.append("convert")
        return 1

    def fake_publish(*args, **kwargs) -> None:
        order.append("reassemble")

    monkeypatch.setattr("canedge_cyphal.cli.convert_tree", fake_convert)
    monkeypatch.setattr("canedge_cyphal.reassemble.publish_session", fake_publish)
    result = runner.invoke(app, _dirs(tmp_path))
    assert result.exit_code == 1
    assert order == ["convert", "reassemble"]


def test_verbose_and_quiet_cancel(tmp_path: Path) -> None:
    result = runner.invoke(app, ["-v", "-q", *_dirs(tmp_path)])
    text = result.output + (result.stderr or "")
    assert result.exit_code == 0
    assert "no files to convert" in text
    assert "no sessions to reassemble" in text


def test_workers_zero_still_exits_2(tmp_path: Path) -> None:
    result = runner.invoke(app, ["--workers", "0", *_dirs(tmp_path)])
    assert result.exit_code == 2


def _marker_blocked_mf4(tmp_path: Path) -> None:
    source = tmp_path / "mf4" / "ABCD" / "00000007" / "00000001-00000020.MF4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"x")
    marker = source.with_name(source.name + ".error")
    marker.write_bytes(b"stuck")
    os.utime(source, (10, 10))
    os.utime(marker, (20, 20))


def test_idle_convert_logs_one_line_and_hides_the_marker_skip(tmp_path: Path) -> None:
    _marker_blocked_mf4(tmp_path)
    result = runner.invoke(
        app,
        [
            "--skip-reassemble",
            "--mf4-dir",
            str(tmp_path / "mf4"),
            "--frames-dir",
            str(tmp_path / "frames"),
        ],
    )
    text = result.output + (result.stderr or "")
    assert result.exit_code == 0
    assert "no files to convert" in text
    assert "converting " not in text
    assert "converted in " not in text
    assert "error marker is newer" not in text


def test_one_quiet_keeps_notice_and_hides_the_marker_skip(tmp_path: Path) -> None:
    _marker_blocked_mf4(tmp_path)
    result = runner.invoke(
        app,
        [
            "-q",
            "--skip-reassemble",
            "--mf4-dir",
            str(tmp_path / "mf4"),
            "--frames-dir",
            str(tmp_path / "frames"),
        ],
    )
    text = result.output + (result.stderr or "")
    assert result.exit_code == 0
    assert "NOTICE no files to convert" in text
    assert "error marker is newer" not in text
    assert "converting " not in text


def test_two_quiets_hide_the_idle_line(tmp_path: Path) -> None:
    _marker_blocked_mf4(tmp_path)
    result = runner.invoke(
        app,
        [
            "-qq",
            "--skip-reassemble",
            "--mf4-dir",
            str(tmp_path / "mf4"),
            "--frames-dir",
            str(tmp_path / "frames"),
        ],
    )
    text = result.output + (result.stderr or "")
    assert result.exit_code == 0
    assert "error marker is newer" not in text
    assert "no files to convert" not in text
    assert text.strip() == ""


def test_two_verboses_show_the_marker_skip(tmp_path: Path) -> None:
    _marker_blocked_mf4(tmp_path)
    result = runner.invoke(
        app,
        [
            "-vv",
            "--skip-reassemble",
            "--mf4-dir",
            str(tmp_path / "mf4"),
            "--frames-dir",
            str(tmp_path / "frames"),
        ],
    )
    text = result.output + (result.stderr or "")
    assert result.exit_code == 0
    assert "TRACE" in text
    assert (
        "convert skip ABCD/00000007 00000001-00000020.MF4: error marker is newer"
        in text
    )


def test_verbose_shows_a_file_debug_line(tmp_path: Path, monkeypatch) -> None:
    import pyarrow as pa
    from canedge_cyphal.mf4 import FRAME_SCHEMA

    def one_frame(_path: Path) -> pa.Table:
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

    source = tmp_path / "mf4" / "ABCD" / "00000007" / "00000001-00000020.MF4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"x")
    monkeypatch.setattr("canedge_cyphal.mf4.read_mf4_file", one_frame)
    result = runner.invoke(
        app,
        [
            "-v",
            "--skip-reassemble",
            "--mf4-dir",
            str(tmp_path / "mf4"),
            "--frames-dir",
            str(tmp_path / "frames"),
        ],
    )
    text = result.output + (result.stderr or "")
    assert result.exit_code == 0
    assert "convert ABCD/00000007 read 00000001-00000020.MF4 (1 rows)" in text
