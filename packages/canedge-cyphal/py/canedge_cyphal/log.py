from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path
from types import TracebackType
from typing import TextIO, cast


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


TRACE = 5
NOTICE = 25
LOG_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
logging.addLevelName(TRACE, "TRACE")
logging.addLevelName(NOTICE, "NOTICE")


_ExcInfo = (
    bool
    | tuple[type[BaseException], BaseException, TracebackType | None]
    | tuple[None, None, None]
    | BaseException
    | None
)


class Logger(logging.Logger):
    def trace(
        self,
        msg: object,
        *args: object,
        exc_info: _ExcInfo = None,
        stack_info: bool = False,
        stacklevel: int = 1,
        extra: Mapping[str, object] | None = None,
    ) -> None:
        if self.isEnabledFor(TRACE):
            self._log(
                TRACE,
                msg,
                args,
                exc_info=exc_info,
                extra=extra,
                stack_info=stack_info,
                stacklevel=stacklevel,
            )

    def notice(
        self,
        msg: object,
        *args: object,
        exc_info: _ExcInfo = None,
        stack_info: bool = False,
        stacklevel: int = 1,
        extra: Mapping[str, object] | None = None,
    ) -> None:
        if self.isEnabledFor(NOTICE):
            self._log(
                NOTICE,
                msg,
                args,
                exc_info=exc_info,
                extra=extra,
                stack_info=stack_info,
                stacklevel=stacklevel,
            )


# Every logger created before this import is a plain logging.Logger.
# The methods live on that class so those loggers can call them too.
logging.Logger.trace = Logger.trace  # ty: ignore[missing-attribute]
logging.Logger.notice = Logger.notice  # ty: ignore[missing-attribute]


def get_logger(name: str) -> Logger:
    return cast(Logger, logging.getLogger(name))


# verbosity = verbose_count - quiet_count. Values outside the map clamp.
VERBOSITY_LEVELS = {
    -2: logging.WARNING,
    -1: NOTICE,
    0: logging.INFO,
    1: logging.DEBUG,
    2: TRACE,
}


def level_for_verbosity(verbosity: int) -> int:
    lowest = min(VERBOSITY_LEVELS)
    highest = max(VERBOSITY_LEVELS)
    return VERBOSITY_LEVELS[min(max(verbosity, lowest), highest)]


def configure_logging(*, verbosity: int = 0, stream: TextIO) -> None:
    level = level_for_verbosity(verbosity)
    log = logging.getLogger("canedge_cyphal")
    log.handlers.clear()
    log.setLevel(level)
    log.propagate = False
    if stream.isatty():
        from rich.console import Console
        from rich.logging import RichHandler
        from rich.theme import Theme

        # DEBUG stays Rich's green. TRACE and NOTICE have no built-in style.
        handler: logging.Handler = RichHandler(
            console=Console(
                file=stream,
                theme=Theme(
                    {
                        "logging.level.trace": "dim cyan",
                        "logging.level.notice": "cyan",
                    }
                ),
            ),
            show_path=False,
            log_time_format=LOG_TIME_FORMAT,
        )
    else:
        handler = logging.StreamHandler(stream)
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(message)s",
                datefmt=LOG_TIME_FORMAT,
            )
        )
    handler.setLevel(level)
    log.addHandler(handler)
