from __future__ import annotations

from pathlib import Path


def session_label(logger: str, session: int) -> str:
    return f"{logger}/{session:08d}"


def hive_label(session_dir: Path) -> str:
    """Label a hive session directory. Other directories use their name."""
    logger_part = session_dir.parent.name
    session_part = session_dir.name
    if "=" not in logger_part or "=" not in session_part:
        return session_dir.name
    return f"{logger_part.split('=', 1)[1]}/{session_part.split('=', 1)[1]}"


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
