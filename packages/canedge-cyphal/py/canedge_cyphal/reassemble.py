from __future__ import annotations

import logging
import os
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Thread
from typing import TypeVar

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from cyphal_reassemble import TRANSFER_SCHEMA
from cyphal_reassemble.reassemble import (
    reassemble_batches as library_reassemble_batches,
)

from canedge_cyphal.hive import (
    SessionRef,
    cleanup_partial_transfers,
    transfer_dir,
)
from canedge_cyphal.log import format_mib, hive_label
from canedge_cyphal.markers import write_error_marker

OUTPUT_SCHEMA = pa.schema([pa.field("channel", pa.utf8()), *list(TRANSFER_SCHEMA)])
_FRAME_SCHEMA = pa.schema(
    [
        pa.field("timestamp", pa.timestamp("us", tz="UTC")),
        pa.field("id", pa.uint32()),
        pa.field("data", pa.binary()),
    ]
)


class ChannelMapError(ValueError):
    """The channel map cannot be applied."""


@dataclass(frozen=True, slots=True)
class CompiledMap:
    use_rti: bool
    assignment: dict[str, tuple[str, int]]


def compile_channel_map(raw: Mapping[str, Sequence[str]] | None) -> CompiledMap:
    if raw is None:
        return CompiledMap(use_rti=False, assignment={})
    assignment: dict[str, tuple[str, int]] = {}
    for bus, channels in raw.items():
        if len(channels) > 256:
            raise ChannelMapError(
                f"bus {bus!r} has {len(channels)} channels; the maximum is 256"
            )
        for index, channel in enumerate(channels):
            if channel in assignment:
                raise ChannelMapError(f"channel {channel!r} is listed more than once")
            assignment[channel] = (str(bus), index)
    return CompiledMap(use_rti=True, assignment=assignment)


def assign_channel(compiled: CompiledMap, channel: str) -> tuple[str, int | None]:
    if not compiled.use_rti:
        return channel, None
    found = compiled.assignment.get(channel)
    if found is None:
        return channel, 0
    return found


def _project(batch: pa.RecordBatch, rti: int | None) -> pa.RecordBatch:
    timestamp = batch.column("timestamp")
    utc = pa.timestamp("us", tz="UTC")
    if timestamp.type != utc:
        timestamp = pc.cast(timestamp, utc)
    columns = [
        timestamp,
        pc.cast(batch.column("id"), pa.uint32()),
        batch.column("data"),
    ]
    names = ["timestamp", "id", "data"]
    if rti is not None:
        columns.append(pa.array([rti] * batch.num_rows, type=pa.uint8()))
        names.append("rti")
    return pa.RecordBatch.from_arrays(columns, names=names)


def _with_channel(batch: pa.RecordBatch, bus: str) -> pa.RecordBatch:
    channel = pa.array([bus] * batch.num_rows, type=pa.utf8())
    return pa.RecordBatch.from_arrays(
        [channel, *[batch.column(i) for i in range(batch.num_columns)]],
        schema=OUTPUT_SCHEMA,
    )


_QUEUE_WAIT = 0.05
_SCAN_DONE = object()
_T = TypeVar("_T")


def _offer(queue: Queue[_T], item: _T, *, stop: Event, always: bool = False) -> bool:
    while always or not stop.is_set():
        try:
            queue.put(item, timeout=_QUEUE_WAIT)
            return True
        except Full:
            continue
    return False


def reassemble_frame_batches(
    batches: Iterable[pa.RecordBatch],
    *,
    compiled: CompiledMap,
    reassemble_batches: Callable[
        ..., Iterator[pa.RecordBatch]
    ] = library_reassemble_batches,
    session: str = "",
) -> Iterator[pa.RecordBatch]:
    """Yield transfer batches while the frame scan is still running.

    The scan runs on its own thread. Each bus queue and the transfer queue hold
    at most four batches, so a slow writer stalls the scan instead of storing
    the session.
    """
    queues: dict[str, Queue[pa.RecordBatch | None]] = {}
    threads: list[Thread] = []
    out: Queue[tuple[object, object]] = Queue(maxsize=4)
    errors: list[BaseException] = []
    stop = Event()
    logged_channels: set[str] = set()

    def consume(bus: str) -> None:
        def frames() -> Iterator[pa.RecordBatch]:
            while True:
                item = queues[bus].get()
                if item is None:
                    break
                yield item

        try:
            for transfer in reassemble_batches(frames(), trust_schema=True):
                if transfer.num_rows:
                    _offer(out, (bus, transfer), stop=stop)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
            while queues[bus].get() is not None:
                pass
        finally:
            _offer(out, (bus, None), stop=stop, always=True)

    def open_bus(bus: str) -> None:
        if bus in queues:
            return
        queues[bus] = Queue(maxsize=4)
        thread = Thread(
            target=consume, args=(bus,), name=f"canedge-cyphal-{bus}", daemon=True
        )
        threads.append(thread)
        thread.start()

    def feed() -> None:
        try:
            for batch in batches:
                if stop.is_set() or errors:
                    break
                if batch.num_rows == 0:
                    continue
                channels = [
                    value
                    for value in batch.column("channel").unique().to_pylist()
                    if value is not None
                ]
                for channel in channels:
                    if stop.is_set() or errors:
                        break
                    channel_name = str(channel)
                    bus, rti = assign_channel(compiled, channel_name)
                    if channel_name not in logged_channels:
                        logged_channels.add(channel_name)
                        logging.getLogger(__name__).debug(
                            "reassemble %s channel %s -> bus %s rti %s",
                            session,
                            channel_name,
                            bus,
                            "none" if rti is None else rti,
                        )
                    mask = pc.equal(batch.column("channel"), channel)  # ty: ignore[missing-attribute]
                    subset = batch.filter(mask).select(["timestamp", "id", "data"])
                    open_bus(bus)
                    _offer(queues[bus], _project(subset, rti), stop=stop)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            for queue in queues.values():
                _offer(queue, None, stop=stop, always=True)
            _offer(out, (_SCAN_DONE, len(threads)), stop=stop, always=True)
            close = getattr(batches, "close", None)
            if callable(close):
                close()

    feeder = Thread(target=feed, name="canedge-cyphal-scan", daemon=True)
    feeder.start()

    def finish() -> None:
        stop.set()
        while feeder.is_alive() or any(thread.is_alive() for thread in threads):
            try:
                out.get(timeout=_QUEUE_WAIT)
            except Empty:
                continue
        feeder.join()
        for thread in threads:
            thread.join()

    expected: int | None = None
    finished = 0
    try:
        while expected is None or finished < expected:
            kind, payload = out.get()
            if kind is _SCAN_DONE and isinstance(payload, int):
                expected = payload
                continue
            if payload is None:
                finished += 1
                continue
            if isinstance(payload, pa.RecordBatch):
                yield _with_channel(payload, str(kind))
    finally:
        finish()
    if errors:
        raise errors[0]


def iter_session_frames(
    session_dir: Path,
    *,
    batch_size: int,
    db_dir: Path,
    memory_limit: str,
) -> Iterator[pa.RecordBatch]:
    db_dir.mkdir(parents=True, exist_ok=True)
    db_path = db_dir / f"cyphal-reassemble-{os.getpid()}-{uuid.uuid4().hex}.duckdb"
    for suffix in ("", ".wal"):
        Path(str(db_path) + suffix).unlink(missing_ok=True)
    conn = duckdb.connect(str(db_path))
    try:
        conn.execute("SET memory_limit=?", [memory_limit])
        conn.execute("SET temp_directory=?", [str(db_dir)])
        reader = conn.sql(
            """
            select channel, timestamp, id, data
            from read_parquet(?)
            where ide and not err and not rtr
            order by timestamp
            """,
            params=[str(session_dir / "*.parquet")],
        ).to_arrow_reader(batch_size)
        for batch in reader:
            if batch.num_rows:
                yield batch
    finally:
        conn.close()
        for suffix in ("", ".wal"):
            Path(str(db_path) + suffix).unlink(missing_ok=True)


def _transfer_stem() -> str:
    return round(time.time()).to_bytes(4, "big").hex().upper()


def publish_session(
    frames_dir: Path,
    transfer_dir: Path,
    *,
    compiled: CompiledMap,
    batch_size: int,
    db_dir: Path,
    memory_limit: str,
) -> int:
    transfer_dir.mkdir(parents=True, exist_ok=True)
    cleanup_partial_transfers(transfer_dir)
    frame_files = [path for path in frames_dir.glob("*.parquet") if path.is_file()]
    label = hive_label(frames_dir)
    log = logging.getLogger(__name__)
    for path in frame_files:
        log.debug("reassemble %s read %s", label, path.name)
    anchor = max(path.stat().st_mtime for path in frame_files)
    stem = _transfer_stem()
    tmp = transfer_dir / f".{stem}.parquet.tmp"
    final = transfer_dir / f"{stem}.parquet"
    rows = 0
    writer: pq.ParquetWriter | None = None
    counts: Counter[str] = Counter()
    try:
        log.debug("reassemble %s duckdb memory_limit=%s", label, memory_limit)
        batches = reassemble_frame_batches(
            iter_session_frames(
                frames_dir,
                batch_size=batch_size,
                db_dir=db_dir,
                memory_limit=memory_limit,
            ),
            compiled=compiled,
            session=label,
        )
        for batch in batches:
            for value in batch.column("channel").to_pylist():
                if value is not None:
                    counts[str(value)] += 1
            if writer is None:
                writer = pq.ParquetWriter(str(tmp), OUTPUT_SCHEMA, compression="snappy")
            writer.write_batch(batch)
            rows += batch.num_rows
        if writer is None:
            pq.write_table(
                pa.table(
                    {name: [] for name in OUTPUT_SCHEMA.names}, schema=OUTPUT_SCHEMA
                ),
                tmp,
            )
        else:
            writer.close()
            writer = None
        for old in transfer_dir.glob("*.parquet"):
            log.debug("reassemble %s removed %s", label, old.name)
            old.unlink()
        os.replace(tmp, final)
        os.utime(final, (anchor, anchor))
        size = final.stat().st_size
        if counts:
            channel_text = ", ".join(
                f"{name} {counts[name]}" for name in sorted(counts)
            )
            detail = f"{channel_text} ({format_mib(size)})"
        else:
            detail = f"({format_mib(size)})"
        log.info("%s %s", label, detail)
        log.debug("reassemble %s wrote %s %s", label, final.name, detail)
        marker = transfer_dir / "reassemble.error"
        if marker.exists():
            log.debug("reassemble %s removed reassemble.error", label)
        marker.unlink(missing_ok=True)
        return rows
    except Exception as exc:
        if writer is not None:
            writer.close()
        tmp.unlink(missing_ok=True)
        log.error(
            "reassemble %s %s -> %s failed: %s",
            label,
            frames_dir,
            tmp,
            exc,
            exc_info=exc,
        )
        write_error_marker(
            transfer_dir / "reassemble.error",
            stage="reassemble",
            subject=transfer_dir,
            error=exc,
            stderr=str(getattr(exc, "stderr", "")),
            session=label,
        )
        log.info("%s failed", label)
        raise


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
    from canedge_cyphal.hive import DueReason, collect_due_sessions
    from canedge_cyphal.log import (
        count_noun,
        format_duration,
        get_logger,
        session_label,
    )

    log = get_logger(__name__)
    due = collect_due_sessions(sessions, transfers_dir, force=force)
    if due:
        log.notice("reassembling %s...", count_noun(len(due), "session"))
    else:
        log.notice("no sessions to reassemble")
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
    if not due:
        return 0
    elapsed = time.perf_counter() - started
    end = (
        f"{count_noun(successes, 'session')} ({format_mib(total)}) "
        f"reassembled in {format_duration(elapsed)}"
    )
    if failures:
        end += f", {failures} failed"
    log.notice(end)
    return 1 if failures else 0
