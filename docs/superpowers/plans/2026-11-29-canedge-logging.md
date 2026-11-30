# canedge-cyphal Logging Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `canedge-cyphal` log stage and session progress, file-level failures, marker writes, and debug file handling.

**Architecture:** Library modules emit `logging` records on the `canedge_cyphal` logger tree. The Typer command installs one handler and sets the level. A terminal stderr gets Rich; every other stderr gets a plain stream handler. `convert_one`, `convert_tree`, and `publish_session` keep their current return types.

**Tech Stack:** Python 3.11+, stdlib `logging`, `rich>=13`, Typer, pytest `caplog`, existing `canedge-cyphal` hive and convert code.

## Global Constraints

- Spec: `docs/superpowers/specs/2026-11-29-canedge-logging-design.md`
- Dependency floor: `rich>=13` on `canedge-cyphal` only. Do not change `cyphal-reassemble`.
- The CLI is one Typer command (`packages/canedge-cyphal/py/canedge_cyphal/cli.py`), not `convert` / `reassemble` subcommands. `-v` / `--verbose` and `-q` / `--quiet` are options on that command. This is the spec's "argparse shape" decision.
- Logs go to stderr. The level is the handler field. Do not put `INFO` / `WARNING` / `ERROR` inside the message.
- Interactive means `stream.isatty()` is true on the stream the handler writes to. Rich then; otherwise `%(asctime)s %(levelname)s %(message)s` with `%Y-%m-%d %H:%M:%S`.
- Default level INFO, `-v` DEBUG, `-q` WARNING. Both flags together: plain stderr `specify only one of --verbose and --quiet` and exit 2. Not a log record.
- Importing the package does not install a handler. The CLI clears `canedge_cyphal` handlers, sets `propagate` false, and installs one handler.
- Session text is `{logger}/{session:08d}`. Size is parquet bytes written, `f"{nbytes / (1024 * 1024):.1f} MiB"`. Duration is `mm:ss`, or `h:mm:ss` at 3600 seconds or more. One item uses a singular noun.
- Usage errors stay Typer stderr and exit 2, including a bad channel map and `--workers 0` (`min=1` already). Do not log them.
- `convert_one` still returns `int` (0 or 1). `convert_tree` still returns the failure count. `publish_session` still returns the transfer row count.
- No log line per CAN frame or transfer row. No progress bar.
- Commit messages follow Conventional Commits.
- Run tests from the repo root with `uv run --package canedge-cyphal pytest …`. uv uses the package directory, so node ids start at `tests/py/`.

---

## File structure

| Path | Responsibility |
| --- | --- |
| `packages/canedge-cyphal/py/canedge_cyphal/log.py` | Session label, MiB text, duration text, count text, `configure_logging` |
| `packages/canedge-cyphal/py/canedge_cyphal/hive.py` | `Due` / `DueReason` / `session_due`; `session_is_due` becomes a wrapper; skip logs and partial-file debug in `collect_due_sessions` |
| `packages/canedge-cyphal/py/canedge_cyphal/markers.py` | Marker file unchanged; `write_error_marker` takes `session` and logs the warning |
| `packages/canedge-cyphal/py/canedge_cyphal/mf4.py` | Convert file, session, and stage logs |
| `packages/canedge-cyphal/py/canedge_cyphal/reassemble.py` | Reassemble file, session, and stage logs |
| `packages/canedge-cyphal/py/canedge_cyphal/cli.py` | `-v` / `-q`, handler install, call `reassemble_sessions` |
| `packages/canedge-cyphal/pyproject.toml` | `rich>=13` |
| `packages/canedge-cyphal/tests/py/test_log.py` | Format helpers and handler choice |
| `packages/canedge-cyphal/tests/py/test_hive.py` | Due reasons |
| `packages/canedge-cyphal/tests/py/test_markers.py` | Marker warning |
| `packages/canedge-cyphal/tests/py/test_mf4.py` | Convert logs |
| `packages/canedge-cyphal/tests/py/test_reassemble_session.py` | Reassemble logs |
| `packages/canedge-cyphal/tests/py/test_cli.py` | Flags, empty pipeline, quiet and verbose |

---

### Task 1: Format helpers

**Files:**
- Create: `packages/canedge-cyphal/py/canedge_cyphal/log.py`
- Test: `packages/canedge-cyphal/tests/py/test_log.py`

**Interfaces:**
- Consumes: nothing
- Produces:
  - `session_label(logger: str, session: int) -> str`
  - `format_mib(nbytes: int) -> str`
  - `format_duration(seconds: float) -> str`
  - `count_noun(n: int, singular: str) -> str` (`"file"` → `"files"`, `"session"` → `"sessions"`)

- [ ] **Step 1: Write the failing test**

Create `packages/canedge-cyphal/tests/py/test_log.py`:

```python
from canedge_cyphal.log import count_noun, format_duration, format_mib, session_label


def test_session_label_pads_the_session() -> None:
    assert session_label("AABBCCDD", 2) == "AABBCCDD/00000002"


def test_format_mib_uses_one_decimal() -> None:
    assert format_mib(0) == "0.0 MiB"
    assert format_mib(1024 * 1024) == "1.0 MiB"
    assert format_mib(int(12.4 * 1024 * 1024)) == "12.4 MiB"


def test_format_duration_rolls_hours() -> None:
    assert format_duration(0) == "00:00"
    assert format_duration(67) == "01:07"
    assert format_duration(3600 + 70) == "1:01:10"


def test_count_noun_singular_only_for_one() -> None:
    assert count_noun(0, "file") == "0 files"
    assert count_noun(1, "file") == "1 file"
    assert count_noun(2, "session") == "2 sessions"
    assert count_noun(1, "MF4 file") == "1 MF4 file"
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `uv run --package canedge-cyphal pytest tests/py/test_log.py -v`

Expected: FAIL with `ModuleNotFoundError: No module named 'canedge_cyphal.log'`

- [ ] **Step 3: Write the helpers**

Create `packages/canedge-cyphal/py/canedge_cyphal/log.py`:

```python
from __future__ import annotations


def session_label(logger: str, session: int) -> str:
    return f"{logger}/{session:08d}"


def format_mib(nbytes: int) -> str:
    return f"{nbytes / (1024 * 1024):.1f} MiB"


def format_duration(seconds: float) -> str:
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def count_noun(n: int, singular: str) -> str:
    word = singular if n == 1 else f"{singular}s"
    return f"{n} {word}"
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `uv run --package canedge-cyphal pytest tests/py/test_log.py -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add packages/canedge-cyphal/py/canedge_cyphal/log.py packages/canedge-cyphal/tests/py/test_log.py
git commit -m "feat: add logging text helpers"
```

---

### Task 2: Session due reasons

**Files:**
- Modify: `packages/canedge-cyphal/py/canedge_cyphal/hive.py`
- Test: `packages/canedge-cyphal/tests/py/test_hive.py`

**Interfaces:**
- Consumes: `session_label` is not used here
- Produces:
  - `class DueReason(Enum)` with members `EMPTY`, `CURRENT`, `MARKER`, `FIRST`, `FRAMES_NEWER`, `FORCED`
  - `@dataclass(frozen=True, slots=True) class Due` with fields `reason: DueReason`, `frame: Path | None`, `transfer: Path | None`
  - `session_due(frames_dir: Path, transfer_dir: Path, *, force: bool) -> Due`
  - `session_is_due(frames_dir: Path, transfer_dir: Path, *, force: bool) -> bool` true only for `FIRST`, `FRAMES_NEWER`, and `FORCED`

`frame` is the newest `*.parquet` in the frames directory. `transfer` is the newest `*.parquet` in the transfer directory. `*.parquet.tmp` files are not transfers. `reassemble.error` is the marker.

- [ ] **Step 1: Write the failing test**

Append to `packages/canedge-cyphal/tests/py/test_hive.py`. Import `DueReason` and `session_due`.

```python
def test_session_due_names_the_reason_and_the_files(tmp_path: Path):
    frames = tmp_path / "frames"
    out = tmp_path / "transfers"
    frame = frames / "00000003-66019E16.parquet"
    _touch(frame, 10)
    first = session_due(frames, out, force=False)
    assert first.reason is DueReason.FIRST
    assert first.frame == frame
    assert first.transfer is None

    transfer = out / "A1B2C3D4.parquet"
    _touch(transfer, 20)
    assert session_due(frames, out, force=False).reason is DueReason.CURRENT

    _touch(frame, 30)
    newer = session_due(frames, out, force=False)
    assert newer.reason is DueReason.FRAMES_NEWER
    assert newer.frame == frame
    assert newer.transfer == transfer

    _touch(out / "reassemble.error", 40)
    assert session_due(frames, out, force=False).reason is DueReason.MARKER
    forced = session_due(frames, out, force=True)
    assert forced.reason is DueReason.FORCED
    assert forced.frame == frame
    assert forced.transfer == transfer

    assert session_is_due(frames, out, force=False) is False
    assert session_is_due(frames, out, force=True) is True
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `uv run --package canedge-cyphal pytest tests/py/test_hive.py::test_session_due_names_the_reason_and_the_files -v`

Expected: FAIL with `ImportError` for `session_due`

- [ ] **Step 3: Implement `session_due` and keep `session_is_due`**

Add this to `hive.py`. Replace the body of `session_is_due` so it calls `session_due`. Keep `discover_sessions`, `transfer_dir`, and `cleanup_partial_transfers` as they are.

```python
from enum import Enum


class DueReason(Enum):
    EMPTY = "empty"
    CURRENT = "current"
    MARKER = "marker"
    FIRST = "first"
    FRAMES_NEWER = "frames_newer"
    FORCED = "forced"


@dataclass(frozen=True, slots=True)
class Due:
    reason: DueReason
    frame: Path | None
    transfer: Path | None


def _newest(paths: list[Path]) -> Path | None:
    if not paths:
        return None
    return max(paths, key=lambda path: path.stat().st_mtime)


def session_due(frames_dir: Path, transfer_dir: Path, *, force: bool) -> Due:
    frames = [path for path in frames_dir.glob("*.parquet") if path.is_file()]
    transfers = [path for path in transfer_dir.glob("*.parquet") if path.is_file()]
    frame = _newest(frames)
    transfer = _newest(transfers)
    if force:
        return Due(DueReason.FORCED, frame, transfer)
    if frame is None:
        return Due(DueReason.EMPTY, None, transfer)
    marker = transfer_dir / "reassemble.error"
    if marker.is_file() and frame.stat().st_mtime <= marker.stat().st_mtime:
        return Due(DueReason.MARKER, frame, transfer)
    if transfer is None:
        return Due(DueReason.FIRST, frame, None)
    if frame.stat().st_mtime > transfer.stat().st_mtime:
        return Due(DueReason.FRAMES_NEWER, frame, transfer)
    return Due(DueReason.CURRENT, frame, transfer)


def session_is_due(frames_dir: Path, transfer_dir: Path, *, force: bool) -> bool:
    return session_due(frames_dir, transfer_dir, force=force).reason in {
        DueReason.FIRST,
        DueReason.FRAMES_NEWER,
        DueReason.FORCED,
    }
```

Delete `_newest_mtime` if nothing else uses it.

- [ ] **Step 4: Run the hive tests**

Run: `uv run --package canedge-cyphal pytest tests/py/test_hive.py -v`

Expected: PASS, including the existing `session_is_due` tests

- [ ] **Step 5: Commit**

```bash
git add packages/canedge-cyphal/py/canedge_cyphal/hive.py packages/canedge-cyphal/tests/py/test_hive.py
git commit -m "feat: report why a session is due"
```

---

### Task 3: Warn when an error marker is written

**Files:**
- Modify: `packages/canedge-cyphal/py/canedge_cyphal/markers.py`
- Modify: `packages/canedge-cyphal/py/canedge_cyphal/mf4.py` (the `write_error_marker` call in `convert_one`)
- Modify: `packages/canedge-cyphal/py/canedge_cyphal/reassemble.py` (the `write_error_marker` call in `publish_session`)
- Test: `packages/canedge-cyphal/tests/py/test_markers.py`

**Interfaces:**
- Consumes: nothing from Task 1 yet. The session label is a `str` argument.
- Produces: `write_error_marker(path: Path, *, stage: str, subject: Path, error: BaseException, stderr: str = "", session: str) -> None`
  - Marker body stays the current nine lines, including `stderr:`.
  - Logs WARNING on `logging.getLogger("canedge_cyphal.markers")`:
    `wrote error marker {session} stage={stage} path={path} for {subject.name}: {first line of str(error)}`
  - No `exc_info` on this warning.

- [ ] **Step 1: Write the failing test**

Add to `test_markers.py`:

```python
import logging


def test_writing_a_marker_logs_a_warning(tmp_path: Path, caplog):
    target = tmp_path / "00000001-66019E14.MF4.error"
    subject = tmp_path / "00000001-66019E14.MF4"
    caplog.set_level(logging.WARNING, logger="canedge_cyphal")
    write_error_marker(
        target,
        stage="mf4",
        subject=subject,
        error=RuntimeError("CRC mismatch\nmore detail"),
        session="AABBCCDD/00000002",
    )
    warnings = [rec for rec in caplog.records if rec.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert warnings[0].exc_info is None
    assert warnings[0].getMessage() == (
        "wrote error marker AABBCCDD/00000002 "
        f"stage=mf4 path={target} for 00000001-66019E14.MF4: CRC mismatch"
    )
```

Add `session="AABBCCDD/00000007"` to the existing `write_error_marker` call in `test_error_marker_records_host_os_and_versions`.

- [ ] **Step 2: Run the test to verify it fails**

Run: `uv run --package canedge-cyphal pytest tests/py/test_markers.py -v`

Expected: FAIL with `TypeError` (unexpected keyword `session`) or a missing warning

- [ ] **Step 3: Log the warning and thread `session` through the two callers**

In `markers.py`:

```python
import logging


def write_error_marker(
    path: Path,
    *,
    stage: str,
    subject: Path,
    error: BaseException,
    stderr: str = "",
    session: str,
) -> None:
    """Write a plain-text error marker. A later successful run deletes it."""
    lines = [
        f"time: {datetime.now(timezone.utc).isoformat()}",  # noqa: UP017
        f"hostname: {socket.gethostname()}",
        f"os: {platform.platform()}",
        f"canedge-cyphal: {_version('canedge-cyphal')}",
        f"cyphal-reassemble: {_version('cyphal-reassemble')}",
        f"path: {subject}",
        f"stage: {stage}",
        f"error: {type(error).__name__}: {error}",
        f"stderr: {stderr}",
        "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines))
    first = str(error).splitlines()[0]
    logging.getLogger(__name__).warning(
        "wrote error marker %s stage=%s path=%s for %s: %s",
        session,
        stage,
        path,
        subject.name,
        first,
    )
```

Add `hive_label` to `log.py` and test it in `test_log.py`:

```python
def hive_label(session_dir: Path) -> str:
    """Label a hive session directory. Other directories use their name."""
    logger_part = session_dir.parent.name
    session_part = session_dir.name
    if "=" not in logger_part or "=" not in session_part:
        return session_dir.name
    return f"{logger_part.split('=', 1)[1]}/{session_part.split('=', 1)[1]}"
```

```python
def test_hive_label_reads_a_hive_directory(tmp_path: Path) -> None:
    from canedge_cyphal.log import hive_label

    hive = tmp_path / "logger=AABBCCDD" / "session=00000002"
    assert hive_label(hive) == "AABBCCDD/00000002"
    assert hive_label(tmp_path / "frames") == "frames"
```

In `convert_one`, pass `session=session_label(chosen.logger, chosen.session)`. In `publish_session`, pass `session=hive_label(frames_dir)`. Do not add the ERROR log in this task. Existing failure tests use a frames directory that is not a hive path; `hive_label` must not raise on those.

- [ ] **Step 4: Run marker, convert, and reassemble tests**

Run: `uv run --package canedge-cyphal pytest tests/py/test_markers.py tests/py/test_mf4.py tests/py/test_reassemble_session.py -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add packages/canedge-cyphal/py/canedge_cyphal/markers.py packages/canedge-cyphal/py/canedge_cyphal/mf4.py packages/canedge-cyphal/py/canedge_cyphal/reassemble.py packages/canedge-cyphal/tests/py/test_markers.py
git commit -m "feat: warn when an error marker is written"
```

---

### Task 4: CLI handler and verbosity flags

**Files:**
- Modify: `packages/canedge-cyphal/py/canedge_cyphal/log.py`
- Modify: `packages/canedge-cyphal/py/canedge_cyphal/cli.py`
- Modify: `packages/canedge-cyphal/pyproject.toml`
- Test: `packages/canedge-cyphal/tests/py/test_log.py`
- Test: `packages/canedge-cyphal/tests/py/test_cli.py`

**Interfaces:**
- Consumes: the `canedge_cyphal` logger tree
- Produces: `configure_logging(*, verbose: bool, quiet: bool, stream: TextIO) -> None`
  - Raises `ValueError("specify only one of --verbose and --quiet")` when both are true
  - Level is DEBUG, WARNING, or INFO
  - `RichHandler` when `stream.isatty()` else `StreamHandler(stream)` with the format in Global Constraints
  - `show_path=False` on the Rich handler. Rich console is `Console(file=stream)`
  - Replaces handlers on `logging.getLogger("canedge_cyphal")` and sets `propagate` false

- [ ] **Step 1: Write the failing tests**

Append to `test_log.py`:

```python
import io
import logging

from canedge_cyphal.log import configure_logging


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_configure_logging_uses_a_stream_handler_when_not_a_tty() -> None:
    stream = io.StringIO()
    configure_logging(verbose=False, quiet=False, stream=stream)
    log = logging.getLogger("canedge_cyphal")
    assert log.propagate is False
    assert log.level == logging.INFO
    assert isinstance(log.handlers[-1], logging.StreamHandler)
    log.info("AABBCCDD/00000002 1 file (1.0 MiB)")
    text = stream.getvalue()
    assert " INFO AABBCCDD/00000002 1 file (1.0 MiB)" in text
    assert text[:19].count("-") == 2


def test_configure_logging_uses_rich_on_a_tty() -> None:
    from rich.logging import RichHandler

    configure_logging(verbose=True, quiet=False, stream=_Tty())
    log = logging.getLogger("canedge_cyphal")
    assert log.level == logging.DEBUG
    assert isinstance(log.handlers[-1], RichHandler)


def test_configure_logging_rejects_both_flags() -> None:
    try:
        configure_logging(verbose=True, quiet=True, stream=io.StringIO())
    except ValueError as exc:
        assert str(exc) == "specify only one of --verbose and --quiet"
    else:
        raise AssertionError("expected ValueError")
```

Append to `test_cli.py`:

```python
def test_verbose_and_quiet_together_exit_2(tmp_path: Path) -> None:
    result = runner.invoke(app, ["-v", "-q", *_dirs(tmp_path)])
    assert result.exit_code == 2
    assert "specify only one of --verbose and --quiet" in result.output


def test_workers_zero_still_exits_2(tmp_path: Path) -> None:
    result = runner.invoke(app, ["--workers", "0", *_dirs(tmp_path)])
    assert result.exit_code == 2
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --package canedge-cyphal pytest tests/py/test_log.py::test_configure_logging_uses_a_stream_handler_when_not_a_tty tests/py/test_cli.py::test_verbose_and_quiet_together_exit_2 -v`

Expected: FAIL with `ImportError` for `configure_logging`, and the CLI test fails because `-v` is unknown

- [ ] **Step 3: Implement the handler and the flags**

Add `rich>=13` to `packages/canedge-cyphal/pyproject.toml` dependencies.

Append to `log.py`:

```python
import logging
import sys
from typing import TextIO


def configure_logging(*, verbose: bool, quiet: bool, stream: TextIO) -> None:
    if verbose and quiet:
        raise ValueError("specify only one of --verbose and --quiet")
    if verbose:
        level = logging.DEBUG
    elif quiet:
        level = logging.WARNING
    else:
        level = logging.INFO
    log = logging.getLogger("canedge_cyphal")
    log.handlers.clear()
    log.setLevel(level)
    log.propagate = False
    if stream.isatty():
        from rich.console import Console
        from rich.logging import RichHandler

        handler: logging.Handler = RichHandler(
            console=Console(file=stream),
            show_path=False,
        )
    else:
        handler = logging.StreamHandler(stream)
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
        )
    handler.setLevel(level)
    log.addHandler(handler)
```

`sys` is unused. Do not import it.

In `cli.py`, add options on `cli` next to the other options:

```python
def cli(
    verbose: Annotated[
        bool,
        typer.Option("--verbose", "-v", help="Log file handling at debug level."),
    ] = False,
    quiet: Annotated[
        bool,
        typer.Option(
            "--quiet",
            "-q",
            help="Hide session summaries. Show warnings and errors.",
        ),
    ] = False,
) -> None:
    """Add these two parameters beside the other options on `cli`."""
```

At the start of the `cli` function body, before the skip-both check:

```python
try:
    configure_logging(verbose=verbose, quiet=quiet, stream=sys.stderr)
except ValueError as exc:
    typer.echo(str(exc), err=True)
    raise typer.Exit(code=2) from exc
```

Import `configure_logging` and `sys`. Leave `typer.echo("nothing to do")` and `typer.echo(str(exc))` until Task 6.

- [ ] **Step 4: Run the tests**

Run: `uv run --package canedge-cyphal pytest tests/py/test_log.py tests/py/test_cli.py -v`

Expected: PASS. Sync the env first if rich is missing: `uv sync --all-packages`.

- [ ] **Step 5: Commit**

```bash
git add packages/canedge-cyphal/py/canedge_cyphal/log.py packages/canedge-cyphal/py/canedge_cyphal/cli.py packages/canedge-cyphal/pyproject.toml packages/canedge-cyphal/tests/py/test_log.py packages/canedge-cyphal/tests/py/test_cli.py uv.lock
git commit -m "feat: add verbosity flags and a stderr log handler"
```

---

### Task 5: Convert file, session, and stage logs

**Files:**
- Modify: `packages/canedge-cyphal/py/canedge_cyphal/mf4.py`
- Test: `packages/canedge-cyphal/tests/py/test_mf4.py`

**Interfaces:**
- Consumes: `session_label`, `format_mib`, `format_duration`, `count_noun`, `write_error_marker(..., session=)`
- Produces: the same `convert_one(...) -> int` and `convert_tree(...) -> int`

Message text, exactly:

- Debug read: `convert {label} read {source.name} ({table.num_rows} rows)`
- Debug write: `convert {label} wrote {dest.name} ({format_mib(dest.stat().st_size)})`
- Debug marker removed: `convert {label} removed {marker.name}`
- Debug stale parquet removed: `convert {label} removed {parquet.name}`
- Debug older upload dropped, inside `choose_newest`, when a higher upload replaces one: `convert {label} dropped {old.name} for {new.name}`
- Debug binary, both success returns of `resolve_canedge_mf4`: `convert using {path}`
- Debug up to date: `convert skip {label} {source.name}: {dest.name} is already newer`
- Warning marker skip: `convert skip {label} {source.name}: error marker is newer ({marker.name})`
- Error, with `exc_info=exc`: `convert {label} {source.name} -> {dest} failed: {exc}`
- Stage start: `converting {count_noun(len(jobs), "MF4 file")}...`
- Session, when that session's jobs have all finished: `{label} {count_noun(ok, "file")} ({format_mib(nbytes)})` and, only if `failed` is not zero, `, {failed} failed`
- Stage end: `{count_noun(ok, "file")} ({format_mib(nbytes)}) converted in {format_duration(elapsed)}` and, only if failures are not zero, `, {failures} failed`

A marker skip and an up-to-date skip are not jobs, so they are absent from the start count. Log the session line from the parent as soon as that session's futures have finished (`as_completed`), not after the whole pool. `convert_one` still returns 0 or 1. The parent stats `dest` only after a 0 result.

- [ ] **Step 1: Write the failing tests**

Append to `test_mf4.py`:

```python
import logging
import re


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
        r"convert ABCD/00000007 wrote 00000001-00000020.parquet \(\d+\.\d MiB\)", text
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
    caplog.set_level(logging.DEBUG, logger="canedge_cyphal")

    assert convert_tree(mf4, frames, workers=2) == 0

    text = _messages(caplog)
    assert "converting 2 MF4 files..." in text
    assert (
        "convert skip AAAA/00000001 00000002-00000010.MF4: 00000002-00000010.parquet is already newer"
        in text
    )
    assert any(
        line.startswith(
            "convert skip CCCC/00000003 00000001-00000010.MF4: error marker is newer"
        )
        for line in text
    )
    assert "AAAA/00000001 1 file" in "\n".join(text)
    assert "BBBB/00000002 1 file" in "\n".join(text)
    assert any(
        line.startswith("2 files (") and "converted in " in line for line in text
    )
    info = [rec.getMessage() for rec in caplog.records if rec.levelno == logging.INFO]
    assert not any(line.startswith("CCCC/") for line in info)
    assert sum(line.startswith("AAAA/00000001 ") for line in info) == 1
    assert sum(line.startswith("BBBB/00000002 ") for line in info) == 1
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --package canedge-cyphal pytest tests/py/test_mf4.py::test_convert_one_logs_the_read_and_the_write tests/py/test_mf4.py::test_convert_tree_logs_two_sessions_and_skips -v`

Expected: FAIL because those messages are absent

- [ ] **Step 3: Implement the convert logs**

Use `logging.getLogger(__name__)` in `mf4.py`. In `choose_newest`, when `current is not None` and `file.upload > current.upload`, log the dropped-upload debug line before replacing the dict entry.

Replace `should_convert`'s use inside `convert_tree` with an explicit branch so the skip reason is known. Keep `should_convert` itself for its existing tests.

```python
def _consider(chosen: CANedgeFile, dest: Path) -> str | None:
    """Return 'marker', 'current', or None when the file should be converted."""
    source = chosen.path
    marker = _error_marker(source)
    label = session_label(chosen.logger, chosen.session)
    log = logging.getLogger(__name__)
    if marker.exists() and source.stat().st_mtime <= marker.stat().st_mtime:
        log.warning(
            "convert skip %s %s: error marker is newer (%s)",
            label,
            source.name,
            marker.name,
        )
        return "marker"
    if dest.exists() and source.stat().st_mtime <= dest.stat().st_mtime:
        log.debug(
            "convert skip %s %s: %s is already newer",
            label,
            source.name,
            dest.name,
        )
        return "current"
    return None
```

`convert_one` logs the error with `exc_info=exc` before `write_error_marker`. On success it logs the read, the write, and a removed marker. `_drop_stale_uploads` logs each removed parquet immediately before `parquet.unlink`:

```python
log = logging.getLogger(__name__)
label = session_label(chosen.logger, chosen.session)
log.debug("convert %s removed %s", label, parquet.name)
parquet.unlink(missing_ok=True)
```

`resolve_canedge_mf4` logs `convert using %s` immediately before each `return path`.

Build `jobs` with `_consider`, then run the pool below. Keep the source glob, `choose_newest`, and the `resolve_canedge_mf4()` call when `jobs` is non-empty.

```python
jobs: list[tuple[CANedgeFile, Path, Path]] = []
for chosen in choose_newest(sources):
    dest = (
        frames_dir
        / f"logger={chosen.logger}"
        / f"session={chosen.session:08d}"
        / f"{chosen.path.stem}.parquet"
    )
    if _consider(chosen, dest) is not None:
        continue
    jobs.append((chosen, dest, mf4_dir))
```

```python
from collections import defaultdict
from concurrent.futures import as_completed
import time

log = logging.getLogger(__name__)
log.info("converting %s...", count_noun(len(jobs), "MF4 file"))
started = time.perf_counter()
groups: dict[tuple[str, int], list[tuple[CANedgeFile, Path, Path]]] = defaultdict(list)
for chosen, dest, root in jobs:
    groups[(chosen.logger, chosen.session)].append((chosen, dest, root))
pending = {key: len(group) for key, group in groups.items()}
ok_files = {key: 0 for key in groups}
ok_bytes = {key: 0 for key in groups}
fail_files = {key: 0 for key in groups}
future_map = {}
with ThreadPoolExecutor(max_workers=workers) as executor:
    for key, group in groups.items():
        for chosen, dest, root in group:
            future = executor.submit(convert_one, chosen, dest, root)
            future_map[future] = (key, dest)
    for future in as_completed(future_map):
        key, dest = future_map[future]
        failed = future.result()
        if failed:
            fail_files[key] += 1
        else:
            ok_files[key] += 1
            ok_bytes[key] += dest.stat().st_size
        pending[key] -= 1
        if pending[key] == 0:
            message = (
                f"{session_label(*key)} "
                f"{count_noun(ok_files[key], 'file')} ({format_mib(ok_bytes[key])})"
            )
            if fail_files[key]:
                message += f", {fail_files[key]} failed"
            log.info(message)
elapsed = time.perf_counter() - started
total_ok = sum(ok_files.values())
total_bytes = sum(ok_bytes.values())
total_fail = sum(fail_files.values())
end = (
    f"{count_noun(total_ok, 'file')} ({format_mib(total_bytes)}) "
    f"converted in {format_duration(elapsed)}"
)
if total_fail:
    end += f", {total_fail} failed"
log.info(end)
return total_fail
```

The session and end lines do not include the exception text. An empty `jobs` list still enters `ThreadPoolExecutor`, so `test_convert_tree_uses_a_thread_pool` still sees `max_workers=3`. `as_completed` of an empty map yields nothing.

- [ ] **Step 4: Run the convert tests**

Run: `uv run --package canedge-cyphal pytest tests/py/test_mf4.py -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add packages/canedge-cyphal/py/canedge_cyphal/mf4.py packages/canedge-cyphal/tests/py/test_mf4.py
git commit -m "feat: log convert sessions, files, and failures"
```

---

### Task 6: Reassemble logs and the stage lines

**Files:**
- Modify: `packages/canedge-cyphal/py/canedge_cyphal/hive.py`
- Modify: `packages/canedge-cyphal/py/canedge_cyphal/reassemble.py`
- Modify: `packages/canedge-cyphal/py/canedge_cyphal/cli.py`
- Test: `packages/canedge-cyphal/tests/py/test_reassemble_session.py`
- Test: `packages/canedge-cyphal/tests/py/test_cli.py`

**Interfaces:**
- Consumes: `Due`, `DueReason`, `session_due`, `session_label`, `format_mib`, `format_duration`, `count_noun`, `publish_session`, `transfer_dir`, `cleanup_partial_transfers`
- Produces:
  - `collect_due_sessions(sessions: list[SessionRef], transfers_dir: Path, *, force: bool) -> list[tuple[SessionRef, Due]]`
  - `reassemble_sessions(sessions: list[SessionRef], transfers_dir: Path, *, compiled: CompiledMap, batch_size: int, db_dir: Path, memory_limit: str, force: bool) -> int` returning 1 when any session raised, else 0
  - `publish_session` still returns `int`

`collect_due_sessions` calls `cleanup_partial_transfers` on each transfer directory, then `session_due`. It logs the skip warning and the up-to-date debug line. It does not log "again" or "--force".

`cleanup_partial_transfers` logs each temp file it deletes. Use `hive_label(transfer_dir)` as the label.

```python
from canedge_cyphal.log import hive_label

log = logging.getLogger(__name__)
label = hive_label(transfer_dir)
for path in transfer_dir.glob(".*.parquet.tmp"):
    log.debug("reassemble %s removed %s", label, path.name)
    path.unlink(missing_ok=True)
```

`reassemble_sessions` logs `reassembling {count_noun(len(due), "session")}...` first. For each due session, immediately before `publish_session`:

- `FRAMES_NEWER`: INFO `reassemble {label} again: frame {due.frame.name} is newer than {due.transfer.name}`
- `FORCED`: DEBUG `reassemble {label} because --force` and no "again" line, even if a frame is newer
- `FIRST`: neither of those lines

On success, `publish_session` logs one INFO line. With channels: `{label} {NAME count, ...} ({size})`, names sorted, joined by `, `. With no transfers: `{label} ({size})`. On exception it logs ERROR with `exc_info` (`reassemble {label} {frames_dir} -> {tmp} failed: {exc}`), writes the marker with `session=label`, logs INFO `{label} failed`, and re-raises. `reassemble_sessions` counts that raise, adds nothing to the end size, and continues. End line: `{count_noun(successes, "session")} ({format_mib(total)}) reassembled in {duration}` plus `, {failures} failed` when failures are not zero. A zero-session run still logs the start and end lines.

Debug inside `publish_session`, one record each:

- `reassemble {label} read {frame.name}` for every frame parquet
- `reassemble {label} duckdb memory_limit={memory_limit}` once, in `publish_session` immediately before it starts the frame iterator. `iter_session_frames` stays free of that log so a test can stub the iterator and still see the line.
- `reassemble {label} channel {channel} -> bus {bus} rti {rti}` the first time a channel is assigned, from `reassemble_frame_batches` via a new keyword `session: str = ""`. `rti` is the string `none` when it is `None`
- `reassemble {label} removed {old.name}` for each previous `*.parquet` deleted
- `reassemble {label} wrote {final.name} {channel text} ({size})` after the replace. The channel text matches the INFO line's channel text and is omitted when there are no transfers
- removing `reassemble.error` after success: `reassemble {label} removed reassemble.error`

`cli._reassemble` filters sessions, calls `reassemble_sessions`, and returns its code. Delete `typer.echo("nothing to do")` and `typer.echo(str(exc))`.

- [ ] **Step 1: Write the failing tests**

Append to `test_reassemble_session.py`:

```python
import logging


def test_publish_session_logs_channels_and_files(tmp_path: Path, monkeypatch, caplog):
    frames_dir = tmp_path / "frames" / "logger=AABBCCDD" / "session=00000002"
    transfer_dir = tmp_path / "transfers" / "logger=AABBCCDD" / "session=00000002"
    frames_dir.mkdir(parents=True)
    (frames_dir / "00000001-66019E14.parquet").write_bytes(b"x")
    _stub_publish(monkeypatch)
    caplog.set_level(logging.DEBUG, logger="canedge_cyphal")
    rows = publish_session(
        frames_dir,
        transfer_dir,
        compiled=compile_channel_map(None),
        batch_size=1024,
        db_dir=tmp_path / "db",
        memory_limit="256MB",
    )
    assert rows == 1
    info = [rec.getMessage() for rec in caplog.records if rec.levelno == logging.INFO]
    assert any(line.startswith("AABBCCDD/00000002 CAN1 1 (") for line in info)
    debug = [rec.getMessage() for rec in caplog.records if rec.levelno == logging.DEBUG]
    assert "reassemble AABBCCDD/00000002 read 00000001-66019E14.parquet" in debug
    assert "reassemble AABBCCDD/00000002 duckdb memory_limit=256MB" in debug
    assert any(line.startswith("reassemble AABBCCDD/00000002 wrote ") for line in debug)


def test_publish_session_logs_one_error_for_the_transfer_file(
    tmp_path: Path, monkeypatch, caplog
):
    frames_dir = tmp_path / "frames" / "logger=AABBCCDD" / "session=00000002"
    transfer_dir = tmp_path / "transfers" / "logger=AABBCCDD" / "session=00000002"
    frames_dir.mkdir(parents=True)
    (frames_dir / "a.parquet").write_bytes(b"x")

    def boom(*_args, **_kwargs):
        raise RuntimeError("cyphal-reassemble exited 1")

    _stub_publish(monkeypatch, reassemble=boom)
    caplog.set_level(logging.DEBUG, logger="canedge_cyphal")
    with pytest.raises(RuntimeError):
        publish_session(
            frames_dir,
            transfer_dir,
            compiled=compile_channel_map(None),
            batch_size=1024,
            db_dir=tmp_path / "db",
            memory_limit="256MB",
        )
    errors = [rec for rec in caplog.records if rec.levelno == logging.ERROR]
    assert len(errors) == 1
    assert errors[0].exc_info is not None
    assert "reassemble AABBCCDD/00000002" in errors[0].getMessage()
    assert "failed: cyphal-reassemble exited 1" in errors[0].getMessage()
    assert any(
        rec.levelno == logging.INFO and rec.getMessage() == "AABBCCDD/00000002 failed"
        for rec in caplog.records
    )
    assert any(
        rec.levelno == logging.WARNING
        and "stage=reassemble" in rec.getMessage()
        and "reassemble.error" in rec.getMessage()
        for rec in caplog.records
    )
```

Append this test. It needs `SessionRef` imported from `canedge_cyphal.hive` and `reassemble_sessions` imported from `canedge_cyphal.reassemble`.

```python
def test_reassemble_sessions_logs_again_force_and_a_blocked_session(
    tmp_path: Path, monkeypatch, caplog
):
    from canedge_cyphal.hive import SessionRef
    from canedge_cyphal.reassemble import reassemble_sessions

    def hive(logger: str, session: str) -> tuple[Path, Path]:
        frames = tmp_path / "frames" / f"logger={logger}" / f"session={session}"
        transfers = tmp_path / "transfers" / f"logger={logger}" / f"session={session}"
        frames.mkdir(parents=True)
        transfers.mkdir(parents=True)
        return frames, transfers

    again_frames, again_transfers = hive("AAAA", "00000001")
    frame = again_frames / "00000003-66019E16.parquet"
    frame.write_bytes(b"x")
    os.utime(frame, (30, 30))
    old = again_transfers / "A1B2C3D4.parquet"
    old.write_bytes(b"old")
    os.utime(old, (10, 10))

    force_frames, _force_transfers = hive("BBBB", "00000002")
    (force_frames / "00000001-66019E14.parquet").write_bytes(b"x")

    blocked_frames, blocked_transfers = hive("CCCC", "00000003")
    blocked_frame = blocked_frames / "00000001-66019E14.parquet"
    blocked_frame.write_bytes(b"x")
    os.utime(blocked_frame, (10, 10))
    marker = blocked_transfers / "reassemble.error"
    marker.write_text("stuck\n")
    os.utime(marker, (20, 20))

    _stub_publish(monkeypatch)
    caplog.set_level(logging.DEBUG, logger="canedge_cyphal")
    sessions = [
        SessionRef("AAAA", 1, again_frames),
        SessionRef("BBBB", 2, force_frames),
        SessionRef("CCCC", 3, blocked_frames),
    ]
    code = reassemble_sessions(
        sessions,
        tmp_path / "transfers",
        compiled=compile_channel_map(None),
        batch_size=1024,
        db_dir=tmp_path / "db",
        memory_limit="256MB",
        force=False,
    )
    assert code == 0
    messages = [rec.getMessage() for rec in caplog.records]
    assert "reassembling 2 sessions..." in messages
    assert (
        "reassemble AAAA/00000001 again: frame 00000003-66019E16.parquet "
        "is newer than A1B2C3D4.parquet"
    ) in messages
    assert sum("again:" in line for line in messages) == 1
    assert any(
        line.startswith("2 sessions (") and "reassembled in " in line
        for line in messages
    )
    info = [rec.getMessage() for rec in caplog.records if rec.levelno == logging.INFO]
    assert not any(line.startswith("CCCC/") for line in info)
    assert any(
        rec.levelno == logging.WARNING
        and rec.getMessage()
        == "reassemble skip CCCC/00000003: reassemble.error is newer than the frame parquets"
        for rec in caplog.records
    )

    caplog.clear()
    code = reassemble_sessions(
        [SessionRef("BBBB", 2, force_frames)],
        tmp_path / "transfers",
        compiled=compile_channel_map(None),
        batch_size=1024,
        db_dir=tmp_path / "db",
        memory_limit="256MB",
        force=True,
    )
    assert code == 0
    debug = [rec.getMessage() for rec in caplog.records if rec.levelno == logging.DEBUG]
    assert "reassemble BBBB/00000002 because --force" in debug
    assert not any("again:" in rec.getMessage() for rec in caplog.records)
```

Update `test_empty_pipeline` in `test_cli.py`:

```python
def test_empty_pipeline(tmp_path: Path) -> None:
    result = runner.invoke(app, _dirs(tmp_path))
    text = result.output + (result.stderr or "")
    assert result.exit_code == 0
    assert "nothing to do" not in text
    assert "converting 0 MF4 files..." in text
    assert "reassembling 0 sessions..." in text
    assert "0 files (0.0 MiB) converted in " in text
    assert "0 sessions (0.0 MiB) reassembled in " in text
```

Add `import os` to `test_cli.py`. Add these CLI tests. Build the captured text as `result.output + (result.stderr or "")`.

```python
def test_quiet_hides_the_stage_line_and_keeps_the_marker_warning(
    tmp_path: Path,
) -> None:
    source = tmp_path / "mf4" / "ABCD" / "00000007" / "00000001-00000020.MF4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"x")
    marker = source.with_name(source.name + ".error")
    marker.write_bytes(b"stuck")
    os.utime(source, (10, 10))
    os.utime(marker, (20, 20))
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
    assert (
        "convert skip ABCD/00000007 00000001-00000020.MF4: error marker is newer"
        in text
    )
    assert "converting " not in text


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
```

- [ ] **Step 2: Run the new reassemble test to verify it fails**

Run: `uv run --package canedge-cyphal pytest tests/py/test_reassemble_session.py::test_publish_session_logs_channels_and_files tests/py/test_cli.py::test_empty_pipeline -v`

Expected: FAIL because the INFO line and the stage lines are absent. `test_empty_pipeline` still sees `nothing to do`.

- [ ] **Step 3: Implement reassemble logging and switch the CLI**

Add `collect_due_sessions` to `hive.py`:

```python
def collect_due_sessions(
    sessions: list[SessionRef],
    transfers_dir: Path,
    *,
    force: bool,
) -> list[tuple[SessionRef, Due]]:
    from canedge_cyphal.log import session_label

    log = logging.getLogger(__name__)
    due: list[tuple[SessionRef, Due]] = []
    for ref in sessions:
        dest = transfer_dir(transfers_dir, ref)
        cleanup_partial_transfers(dest)
        decision = session_due(ref.frames_path, dest, force=force)
        label = session_label(ref.logger, ref.session)
        if decision.reason is DueReason.MARKER:
            log.warning(
                "reassemble skip %s: reassemble.error is newer than the frame parquets",
                label,
            )
        elif decision.reason is DueReason.CURRENT:
            name = (
                decision.transfer.name if decision.transfer is not None else "transfer"
            )
            log.debug("reassemble skip %s: %s is already newer", label, name)
        if decision.reason in {
            DueReason.FIRST,
            DueReason.FRAMES_NEWER,
            DueReason.FORCED,
        }:
            due.append((ref, decision))
    return due
```

`hive.py` needs `import logging`.

In `publish_session`, after `frame_files` is built:

```python
from canedge_cyphal.log import format_mib, hive_label

label = hive_label(frames_dir)
log = logging.getLogger(__name__)
for path in frame_files:
    log.debug("reassemble %s read %s", label, path.name)
```

In `publish_session`, immediately before the `reassemble_frame_batches` call:

```python
log.debug("reassemble %s duckdb memory_limit=%s", label, memory_limit)
```

Pass `session=label` into `reassemble_frame_batches`. The first time `assign_channel` runs for a channel string, log:

```python
logging.getLogger(__name__).debug(
    "reassemble %s channel %s -> bus %s rti %s",
    session,
    channel,
    bus,
    "none" if rti is None else rti,
)
```

Keep a `set[str]` of channels already logged so a later batch does not log the same channel again.

Count channels while writing batches:

```python
from collections import Counter

counts: Counter[str] = Counter()
for batch in batches:
    for value in batch.column("channel").to_pylist():
        if value is not None:
            counts[str(value)] += 1
    if writer is None:
        writer = pq.ParquetWriter(str(tmp), OUTPUT_SCHEMA, compression="snappy")
    writer.write_batch(batch)
    rows += batch.num_rows
```

After a successful replace, build one detail string and use it for both records:

```python
detail = f"{channel_text} ({format_mib(size)})" if counts else f"({format_mib(size)})"
log.info("%s %s", label, detail)
log.debug("reassemble %s wrote %s %s", label, final.name, detail)
```

On exception, before `write_error_marker`:

```python
log.error(
    "reassemble %s %s -> %s failed: %s",
    label,
    frames_dir,
    tmp,
    exc,
    exc_info=exc,
)
```

After the marker write, `log.info("%s failed", label)` and re-raise. Log `reassemble {label} removed {name}` immediately before each old parquet unlink and before unlinking `reassemble.error`.

Add `reassemble_sessions` to `reassemble.py`:

```python
def reassemble_sessions(
    sessions: list[SessionRef],
    transfers_dir: Path,
    *,
    compiled: CompiledMap,
    batch_size: int,
    db_dir: Path,
    memory_limit: str,
    force: bool,
) -> int:
    import time

    from canedge_cyphal.hive import DueReason, collect_due_sessions
    from canedge_cyphal.log import (
        count_noun,
        format_duration,
        format_mib,
        session_label,
    )

    log = logging.getLogger(__name__)
    due = collect_due_sessions(sessions, transfers_dir, force=force)
    log.info("reassembling %s...", count_noun(len(due), "session"))
    started = time.perf_counter()
    db_dir.mkdir(parents=True, exist_ok=True)
    failures = 0
    successes = 0
    total = 0
    for ref, decision in due:
        label = session_label(ref.logger, ref.session)
        if decision.reason is DueReason.FRAMES_NEWER:
            log.info(
                "reassemble %s again: frame %s is newer than %s",
                label,
                decision.frame.name if decision.frame is not None else "frame",
                decision.transfer.name if decision.transfer is not None else "transfer",
            )
        elif decision.reason is DueReason.FORCED:
            log.debug("reassemble %s because --force", label)
        dest = transfer_dir(transfers_dir, ref)
        try:
            publish_session(
                ref.frames_path,
                dest,
                compiled=compiled,
                batch_size=batch_size,
                db_dir=db_dir,
                memory_limit=memory_limit,
            )
        except Exception:  # noqa: BLE001
            failures += 1
            continue
        successes += 1
        written = [path for path in dest.glob("*.parquet") if path.is_file()]
        total += sum(path.stat().st_size for path in written)
    elapsed = time.perf_counter() - started
    end = (
        f"{count_noun(successes, 'session')} ({format_mib(total)}) "
        f"reassembled in {format_duration(elapsed)}"
    )
    if failures:
        end += f", {failures} failed"
    log.info(end)
    return 1 if failures else 0
```

Replace `_due_sessions` and `_process_sessions` in `cli.py` by filtering sessions and calling `reassemble_sessions`. Delete both `typer.echo` calls. Keep logger and session filtering in the CLI.

- [ ] **Step 4: Run the package tests**

Run: `uv run --package canedge-cyphal pytest -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add packages/canedge-cyphal/py/canedge_cyphal/hive.py packages/canedge-cyphal/py/canedge_cyphal/reassemble.py packages/canedge-cyphal/py/canedge_cyphal/cli.py packages/canedge-cyphal/tests/py/test_reassemble_session.py packages/canedge-cyphal/tests/py/test_cli.py
git commit -m "feat: log reassemble sessions, files, and failures"
```

---

## Self-review

Spec coverage:

| Spec requirement | Task |
| --- | --- |
| Library emits session and stage lines | Tasks 5 and 6 |
| CLI installs Rich or stream handler and `-v` / `-q` | Task 4 |
| `rich>=13` only on `canedge-cyphal` | Task 4 |
| Session label, MiB, duration, plurals | Task 1 |
| Convert files, size, start, end, per-session completion | Task 5 |
| Reassemble transfers per channel, size, start, end | Task 6 |
| File ERROR with `exc_info` | Tasks 5 and 6 |
| Marker write WARNING from `write_error_marker` | Task 3 |
| Marker-newer skip WARNING, absent from the start count | Tasks 5 and 6 |
| Up-to-date skip is debug | Tasks 5 and 6 |
| "again" INFO, first run silent, `--force` debug and not "again" | Task 6 |
| Debug list: binary, dropped upload, read, write, marker removed, stale parquet, partial tmp, frame parquet, channel map, DuckDB limit, transfer written, old transfer removed | Tasks 5 and 6 |
| No `cyphal-reassemble` changes, no per-row logs | No task touches that package |
| Exit 0 / 1 / 2, bad channel map stays plain stderr | Task 4 leaves Typer's exit 2; Task 6 keeps failure exit 1 |
| `nothing to do` and the echoed exception go away | Task 6 |
| Tests listed in the spec | Tasks 4, 5, and 6 |

The spec's "either side of the subcommand" line is satisfied by Task 4's Typer options, because this branch has no subcommands.
