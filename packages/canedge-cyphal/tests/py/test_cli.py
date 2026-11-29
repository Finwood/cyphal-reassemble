import json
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
    assert result.exit_code == 0
    assert result.stdout.strip() == "nothing to do"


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

    monkeypatch.setattr("canedge_cyphal.cli.publish_session", fake_publish)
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
    monkeypatch.setattr("canedge_cyphal.cli.publish_session", fake_publish)
    result = runner.invoke(app, _dirs(tmp_path))
    assert result.exit_code == 1
    assert order == ["convert", "reassemble"]
