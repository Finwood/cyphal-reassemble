from __future__ import annotations

import logging
import os
import subprocess
import time
from collections import defaultdict
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, NoReturn

import pyarrow as pa
import pyarrow.parquet as pq

from canedge_cyphal.log import (
    count_noun,
    format_duration,
    format_mib,
    get_logger,
    session_label,
)
from canedge_cyphal.markers import write_error_marker

if TYPE_CHECKING:
    import mdf_iter
    import pandas as pd

FRAME_SCHEMA = pa.schema(
    [
        pa.field("channel", pa.string()),
        pa.field("timestamp", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("id", pa.uint32()),
        pa.field("dlc", pa.uint8()),
        pa.field("ide", pa.bool_()),
        pa.field("rtr", pa.bool_()),
        pa.field("err", pa.bool_()),
        pa.field("edl", pa.bool_()),
        pa.field("brs", pa.bool_()),
        pa.field("esi", pa.bool_()),
        pa.field("tx", pa.bool_()),
        pa.field("data", pa.binary()),
    ]
)

# SocketCAN error-class / payload map copied from
# frame_decoding_pipeline.canedge._errors.error_type_dict.
_ERROR_TYPE_DICT: dict[int, tuple[int, bytes]] = {
    0: (0x00000008, bytes(8)),
    1: (0x00000008, bytes([0, 0, 0x01, 0, 0, 0, 0, 0])),
    2: (0x00000008, bytes([0, 0, 0x02, 0, 0, 0, 0, 0])),
    3: (0x00000008, bytes([0, 0, 0x04, 0, 0, 0, 0, 0])),
    4: (0x00000008, bytes([0, 0, 0x01, 0x08, 0, 0, 0, 0])),
    5: (0x00000020, bytes([0, 0, 0x01, 0x19, 0, 0, 0, 0])),
}

DTYPES = {
    "channel": "uint8",
    "timestamp": "datetime64[us, UTC]",
    "id": "uint32",
    "dlc": "uint8",
    "ide": bool,
    "rtr": bool,
    "err": bool,
    "edl": bool,
    "brs": bool,
    "esi": bool,
    "tx": bool,
    "data": object,
}
COLUMNS = list(DTYPES.keys())


@dataclass(frozen=True, slots=True)
class CANedgeFile:
    logger: str
    session: int
    split: int
    upload: int
    path: Path

    @classmethod
    def from_path(cls, path: Path | str) -> CANedgeFile:
        path = Path(path)
        *_, logger_part, session_part = path.parent.parts
        logger = logger_part.rsplit("=", 1)[-1]
        session = session_part.rsplit("=", 1)[-1]
        split, upload_hex = path.stem.split("-")
        return cls(
            logger=logger,
            session=int(session),
            split=int(split),
            upload=int(upload_hex, 16),
            path=path,
        )


def _empty_df():
    import pandas as pd

    return pd.DataFrame(columns=COLUMNS).astype(DTYPES)


def normalize_frames(df: pd.DataFrame) -> pd.DataFrame:
    if len(df) == 0:
        return _empty_df().copy()

    df = df.copy()
    df.reset_index(inplace=True)
    df.rename(
        columns={
            "TimeStamp": "timestamp",
            "BusChannel": "channel",
            "ID": "id",
            "IDE": "ide",
            "DLC": "dlc",
            "DataLength": "width",
            "Dir": "tx",
            "EDL": "edl",
            "ESI": "esi",
            "BRS": "brs",
            "DataBytes": "data",
        },
        inplace=True,
    )
    df["data"] = df.data.map(bytes)
    df["channel"] = "CAN" + df.channel.astype(str)
    df.reset_index(drop=True, inplace=True)
    df["rtr"] = False
    df["err"] = False

    return df[COLUMNS]


def normalize_errors(df: pd.DataFrame) -> pd.DataFrame:
    if len(df) == 0:
        return _empty_df().copy()

    df = df.copy()
    df.reset_index(inplace=True)
    df.rename(
        columns={
            "TimeStamp": "timestamp",
            "BusChannel": "channel",
            "ErrorType": "error_type",
        },
        inplace=True,
    )
    df["channel"] = "CAN" + df.channel.astype(str)

    id_list, data_list = zip(*[_ERROR_TYPE_DICT[et] for et in df.error_type])
    df["id"] = id_list
    df["data"] = data_list
    df["dlc"] = 8
    df["err"] = True
    df["ide"] = False
    df["rtr"] = False
    df["edl"] = False
    df["brs"] = False
    df["esi"] = False
    df["tx"] = False

    df.reset_index(drop=True, inplace=True)

    return df[COLUMNS]


def read_dataframe_from_mdf_file_object(mdf: mdf_iter.MdfFile) -> pd.DataFrame:
    import pandas as pd

    return (
        pd.concat(
            [
                mdf.get_data_frame_can().pipe(normalize_frames),
                mdf.get_data_frame_can_error().pipe(normalize_errors),
            ]
        )
        .sort_values(["timestamp", "channel", "id", "data"])
        .reset_index(drop=True)
    )


def parse_canedge_mf4_file(mf4_file: str | Path | BinaryIO) -> pd.DataFrame:
    import mdf_iter

    mdf = mdf_iter.MdfFile(mf4_file)
    return read_dataframe_from_mdf_file_object(mdf)


def resolve_canedge_mf4() -> Path:
    log = logging.getLogger(__name__)
    env = os.environ.get("CANEDGE_MF4_BIN")
    if env is not None:
        path = Path(env)
        if path.is_file() and os.access(path, os.X_OK):
            log.debug("convert using %s", path)
            return path
    else:
        path = Path(__file__).resolve().parents[2] / "build" / "canedge-mf4"
        if path.is_file() and os.access(path, os.X_OK):
            log.debug("convert using %s", path)
            return path
    raise FileNotFoundError(
        "canedge-mf4 binary not found; build with: make -C packages/canedge-cyphal"
    )


def read_mf4_file_pandas(path: Path) -> pa.Table:
    return pa.Table.from_pandas(parse_canedge_mf4_file(path), schema=FRAME_SCHEMA)


def read_mf4_file(path: Path) -> pa.Table:
    # Stream stdout while the child runs so Arrow IPC writes do not block on a
    # full pipe. capture_output() lets the GIL stall the drain thread, which
    # puts canedge-mf4 to sleep on anon_pipe_write and leaves the core idle.
    proc = subprocess.Popen(
        [resolve_canedge_mf4(), str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdout is not None and proc.stderr is not None

    def _fail_from_child(cause: BaseException | None = None) -> NoReturn:
        stderr = proc.stderr.read() if proc.stderr is not None else b""
        if proc.poll() is None:
            proc.kill()
        code = proc.wait()
        message = stderr.decode("utf-8").strip() or f"canedge-mf4 exited {code}"
        raise RuntimeError(message) from cause

    try:
        with pa.ipc.open_stream(proc.stdout) as reader:
            table = reader.read_all()
    except Exception as exc:  # noqa: BLE001
        _fail_from_child(exc)
    code = proc.wait()
    if code != 0:
        _fail_from_child()
    return table


def choose_newest(paths: Iterable[Path]) -> list[CANedgeFile]:
    log = logging.getLogger(__name__)
    unique: dict[tuple[str, int, int], CANedgeFile] = {}
    for file in map(CANedgeFile.from_path, paths):
        key = file.logger, file.session, file.split
        current = unique.get(key)
        if current is not None and file.upload > current.upload:
            label = session_label(file.logger, file.session)
            log.debug(
                "convert %s dropped %s for %s",
                label,
                current.path.name,
                file.path.name,
            )
        if current is None or file.upload > current.upload:
            unique[key] = file
    return sorted(
        unique.values(), key=lambda item: (item.logger, item.session, item.split)
    )


def should_convert(source: Path, dest: Path) -> bool:
    marker = source.with_name(source.name + ".error")
    if marker.exists() and source.stat().st_mtime <= marker.stat().st_mtime:
        return False
    return (not dest.exists()) or source.stat().st_mtime > dest.stat().st_mtime


def _consider(chosen: CANedgeFile, dest: Path) -> str | None:
    """Return 'marker', 'current', or None when the file should be converted."""
    source = chosen.path
    marker = _error_marker(source)
    label = session_label(chosen.logger, chosen.session)
    log = get_logger(__name__)
    if marker.exists() and source.stat().st_mtime <= marker.stat().st_mtime:
        log.trace(
            "convert skip %s %s: error marker is newer (%s)",
            label,
            source.name,
            marker.name,
        )
        return "marker"
    if dest.exists() and source.stat().st_mtime <= dest.stat().st_mtime:
        log.trace(
            "convert skip %s %s: %s is already newer",
            label,
            source.name,
            dest.name,
        )
        return "current"
    return None


def _error_marker(path: Path) -> Path:
    return path.with_name(path.name + ".error")


def _parse_canedge_file(path: Path) -> CANedgeFile | None:
    try:
        return CANedgeFile.from_path(path)
    except (IndexError, ValueError):
        return None


def _drop_stale_uploads(
    *,
    chosen: CANedgeFile,
    dest: Path,
    mf4_dir: Path,
) -> None:
    log = logging.getLogger(__name__)
    label = session_label(chosen.logger, chosen.session)
    session_dir = dest.parent
    if not session_dir.is_dir():
        return
    source_session = chosen.path.parent.name
    for parquet in session_dir.glob("*.parquet"):
        other = _parse_canedge_file(parquet)
        if other is None:
            continue
        if (other.logger, other.session, other.split) != (
            chosen.logger,
            chosen.session,
            chosen.split,
        ):
            continue
        if other.path.stem == chosen.path.stem:
            continue
        log.debug("convert %s removed %s", label, parquet.name)
        parquet.unlink(missing_ok=True)
        for suffix in (".MF4.error", ".MFC.error"):
            (
                mf4_dir / chosen.logger / source_session / f"{other.path.stem}{suffix}"
            ).unlink(missing_ok=True)


def convert_one(
    chosen: CANedgeFile,
    dest: Path,
    mf4_dir: Path,
    *,
    read_mf4: Callable[[Path], pa.Table] | None = None,
) -> int:
    log = logging.getLogger(__name__)
    label = session_label(chosen.logger, chosen.session)
    source = chosen.path
    reader = read_mf4 if read_mf4 is not None else read_mf4_file
    try:
        table = reader(source)
    except Exception as exc:
        log.error(
            "convert %s %s -> %s failed: %s",
            label,
            source.name,
            dest,
            exc,
            exc_info=exc,
        )
        write_error_marker(
            _error_marker(source),
            stage="mf4",
            subject=source,
            error=exc,
            session=session_label(chosen.logger, chosen.session),
        )
        return 1
    log.debug(
        "convert %s read %s (%s rows)",
        label,
        source.name,
        table.num_rows,
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".parquet.tmp")
    pq.write_table(table, tmp)
    os.replace(tmp, dest)
    log.debug(
        "convert %s wrote %s (%s)",
        label,
        dest.name,
        format_mib(dest.stat().st_size),
    )
    marker = _error_marker(source)
    if marker.exists():
        log.debug("convert %s removed %s", label, marker.name)
        marker.unlink(missing_ok=True)
    _drop_stale_uploads(chosen=chosen, dest=dest, mf4_dir=mf4_dir)
    return 0


def convert_tree(
    mf4_dir: Path,
    frames_dir: Path,
    *,
    workers: int | None = None,
) -> int:
    sources = list(mf4_dir.glob("*/*/*-*.MF[4C]"))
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
    if jobs:
        # A missing binary must fail the run. convert_one would otherwise
        # write an .error marker beside every source and skip them next time.
        resolve_canedge_mf4()
    log = get_logger(__name__)
    if jobs:
        log.notice("converting %s...", count_noun(len(jobs), "MF4 file"))
    else:
        log.notice("no files to convert")
    started = time.perf_counter()
    groups: dict[tuple[str, int], list[tuple[CANedgeFile, Path, Path]]] = defaultdict(
        list
    )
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
    if not jobs:
        return 0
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
    log.notice(end)
    return total_fail
