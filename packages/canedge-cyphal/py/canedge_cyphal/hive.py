from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from canedge_cyphal.log import get_logger, hive_label, session_label


@dataclass(frozen=True, slots=True)
class SessionRef:
    logger: str
    session: int
    frames_path: Path


def discover_sessions(frames_dir: Path) -> list[SessionRef]:
    found: list[SessionRef] = []
    for logger_dir in sorted(frames_dir.glob("logger=*")):
        if not logger_dir.is_dir():
            continue
        logger = logger_dir.name.split("=", 1)[1]
        for session_dir in sorted(logger_dir.glob("session=*")):
            if not session_dir.is_dir() or not any(session_dir.glob("*.parquet")):
                continue
            session = int(session_dir.name.split("=", 1)[1])
            found.append(
                SessionRef(logger=logger, session=session, frames_path=session_dir)
            )
    return found


def transfer_dir(transfers_dir: Path, ref: SessionRef) -> Path:
    return transfers_dir / f"logger={ref.logger}" / f"session={ref.session:08d}"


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


def cleanup_partial_transfers(transfer_dir: Path) -> None:
    if not transfer_dir.is_dir():
        return
    log = logging.getLogger(__name__)
    label = hive_label(transfer_dir)
    for path in transfer_dir.glob(".*.parquet.tmp"):
        log.debug("reassemble %s removed %s", label, path.name)
        path.unlink(missing_ok=True)


def collect_due_sessions(
    sessions: list[SessionRef],
    transfers_dir: Path,
    *,
    force: bool,
) -> list[tuple[SessionRef, Due]]:
    log = get_logger(__name__)
    due: list[tuple[SessionRef, Due]] = []
    for ref in sessions:
        dest = transfer_dir(transfers_dir, ref)
        cleanup_partial_transfers(dest)
        decision = session_due(ref.frames_path, dest, force=force)
        label = session_label(ref.logger, ref.session)
        if decision.reason is DueReason.MARKER:
            log.trace(
                "reassemble skip %s: reassemble.error is newer than the frame parquets",
                label,
            )
        elif decision.reason is DueReason.CURRENT:
            name = (
                decision.transfer.name if decision.transfer is not None else "transfer"
            )
            log.trace("reassemble skip %s: %s is already newer", label, name)
        if decision.reason in {
            DueReason.FIRST,
            DueReason.FRAMES_NEWER,
            DueReason.FORCED,
        }:
            due.append((ref, decision))
    return due
