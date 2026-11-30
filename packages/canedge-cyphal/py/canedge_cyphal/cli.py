from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Annotated

import typer

from canedge_cyphal.hive import SessionRef, discover_sessions
from canedge_cyphal.log import configure_logging
from canedge_cyphal.mf4 import convert_tree
from canedge_cyphal.reassemble import (
    ChannelMapError,
    CompiledMap,
    compile_channel_map,
    reassemble_sessions,
)

_CONVERT = "Convert"
_REASSEMBLE = "Reassemble"

app = typer.Typer(
    name="canedge-cyphal",
    invoke_without_command=True,
    add_completion=False,
    subcommand_metavar="",
    help=(
        "Convert a CANedge MF4 tree into a frame hive and reassemble it "
        "into Cyphal transfer parquet."
    ),
)


def _require_mf4(ctx: typer.Context, value: Path | None) -> Path | None:
    if ctx.params.get("skip_convert"):
        return value
    if value is None:
        raise typer.BadParameter("is required")
    return value


def _require_frames(ctx: typer.Context, value: Path | None) -> Path | None:
    if ctx.params.get("skip_convert") and ctx.params.get("skip_reassemble"):
        return value
    if value is None:
        raise typer.BadParameter("is required")
    return value


def _require_transfers(ctx: typer.Context, value: Path | None) -> Path | None:
    if ctx.params.get("skip_reassemble"):
        return value
    if value is None:
        raise typer.BadParameter("is required")
    return value


def _load_channel_map(path: Path | None) -> CompiledMap:
    if path is None:
        return compile_channel_map(None)
    try:
        raw = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(exc.msg) from exc
    except OSError as exc:
        raise typer.BadParameter(str(exc)) from exc
    if not isinstance(raw, dict):
        raise typer.BadParameter("must be a JSON object")
    try:
        return compile_channel_map(raw)
    except ChannelMapError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _filter_sessions(
    sessions: list[SessionRef],
    loggers: list[str] | None,
    session_ids: list[int] | None,
) -> list[SessionRef]:
    if loggers:
        wanted = set(loggers)
        sessions = [ref for ref in sessions if ref.logger in wanted]
    if session_ids:
        wanted_sessions = set(session_ids)
        sessions = [ref for ref in sessions if ref.session in wanted_sessions]
    return sessions


def _reassemble(
    *,
    frames_dir: Path,
    transfers_dir: Path,
    compiled: CompiledMap,
    batch_size: int,
    db_dir: Path,
    memory_limit: str,
    force: bool,
    loggers: list[str] | None,
    session_ids: list[int] | None,
) -> int:
    sessions = _filter_sessions(discover_sessions(frames_dir), loggers, session_ids)
    return reassemble_sessions(
        sessions,
        transfers_dir,
        compiled=compiled,
        batch_size=batch_size,
        db_dir=db_dir,
        memory_limit=memory_limit,
        force=force,
    )


@app.callback()
def cli(
    verbose: Annotated[
        int,
        typer.Option(
            "--verbose",
            "-v",
            count=True,
            help="Repeat for more detail. One is DEBUG, two is TRACE.",
        ),
    ] = 0,
    quiet: Annotated[
        int,
        typer.Option(
            "--quiet",
            "-q",
            count=True,
            help="Repeat to show less. One is NOTICE, two is WARNING.",
        ),
    ] = 0,
    skip_convert: Annotated[
        bool,
        typer.Option(
            "--skip-convert",
            help="Skip the MF4 conversion stage.",
        ),
    ] = False,
    skip_reassemble: Annotated[
        bool,
        typer.Option(
            "--skip-reassemble",
            help="Skip the Cyphal transfer reassembly stage.",
        ),
    ] = False,
    mf4_dir: Annotated[
        Path | None,
        typer.Option(
            "--mf4-dir",
            "-c",
            callback=_require_mf4,
            envvar="CANEDGE_CYPHAL_MF4_DIR",
            help="MF4 tree.",
            rich_help_panel=_CONVERT,
        ),
    ] = None,
    frames_dir: Annotated[
        Path | None,
        typer.Option(
            "--frames-dir",
            "-f",
            callback=_require_frames,
            envvar="CANEDGE_CYPHAL_FRAMES_DIR",
            help="Frame hive.",
            rich_help_panel=_CONVERT,
        ),
    ] = None,
    workers: Annotated[
        int | None,
        typer.Option(
            "--workers",
            "-j",
            min=1,
            envvar="CANEDGE_CYPHAL_WORKERS",
            help="Maximum conversion threads. The default is min(32, cpu_count + 4).",
            rich_help_panel=_CONVERT,
        ),
    ] = None,
    transfers_dir: Annotated[
        Path | None,
        typer.Option(
            "--transfers-dir",
            "-t",
            callback=_require_transfers,
            envvar="CANEDGE_CYPHAL_TRANSFERS_DIR",
            help="Transfer hive.",
            rich_help_panel=_REASSEMBLE,
        ),
    ] = None,
    batch_size: Annotated[
        int,
        typer.Option(
            min=1,
            envvar="CANEDGE_CYPHAL_BATCH_SIZE",
            help="Frames per reassembly batch.",
            rich_help_panel=_REASSEMBLE,
        ),
    ] = 65536,
    db_dir: Annotated[
        Path,
        typer.Option(
            envvar="CANEDGE_CYPHAL_DB_DIR",
            help="DuckDB temporary directory.",
            rich_help_panel=_REASSEMBLE,
        ),
    ] = Path("/var/tmp"),
    memory_limit: Annotated[
        str,
        typer.Option(
            envvar="CANEDGE_CYPHAL_MEMORY_LIMIT",
            help="DuckDB memory limit.",
            rich_help_panel=_REASSEMBLE,
        ),
    ] = "512MB",
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help="Reassemble sessions that are already current.",
            rich_help_panel=_REASSEMBLE,
        ),
    ] = False,
    logger: Annotated[
        list[str] | None,
        typer.Option(
            "--logger",
            "-l",
            help="Logger id. Repeat for more than one.",
            rich_help_panel=_REASSEMBLE,
        ),
    ] = None,
    session: Annotated[
        list[int] | None,
        typer.Option(
            "--session",
            "-s",
            help="Session number. Repeat for more than one.",
            rich_help_panel=_REASSEMBLE,
        ),
    ] = None,
    channel_map: Annotated[
        CompiledMap | None,
        typer.Option(
            "--channel-map",
            "-m",
            parser=Path,
            callback=_load_channel_map,
            metavar="<path>",
            help="JSON object of bus id to channel names. The list index is rti.",
            rich_help_panel=_REASSEMBLE,
        ),
    ] = None,
) -> None:
    configure_logging(verbosity=verbose - quiet, stream=sys.stderr)

    if skip_convert and skip_reassemble:
        raise typer.BadParameter("refusing to skip both convert and reassemble")

    failures = 0
    if not skip_convert:
        assert mf4_dir is not None and frames_dir is not None
        failures += convert_tree(mf4_dir, frames_dir, workers=workers)
    if not skip_reassemble:
        assert (
            frames_dir is not None
            and transfers_dir is not None
            and channel_map is not None
        )
        failures += _reassemble(
            frames_dir=frames_dir,
            transfers_dir=transfers_dir,
            compiled=channel_map,
            batch_size=batch_size,
            db_dir=db_dir,
            memory_limit=memory_limit,
            force=force,
            loggers=logger,
            session_ids=session,
        )
    if failures:
        raise typer.Exit(code=1)


def main() -> None:
    app()
