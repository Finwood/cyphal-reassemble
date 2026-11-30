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