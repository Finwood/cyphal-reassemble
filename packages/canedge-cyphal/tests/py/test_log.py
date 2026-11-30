import io
import logging
import re
from pathlib import Path

from canedge_cyphal.log import (
    LOG_TIME_FORMAT,
    NOTICE,
    TRACE,
    VERBOSITY_LEVELS,
    configure_logging,
    count_noun,
    format_duration,
    format_mib,
    get_logger,
    level_for_verbosity,
    session_label,
)


def test_session_label_pads_the_session() -> None:
    assert session_label("AABBCCDD", 2) == "AABBCCDD/00000002"


def test_hive_label_reads_a_hive_directory(tmp_path: Path) -> None:
    from canedge_cyphal.log import hive_label

    hive = tmp_path / "logger=AABBCCDD" / "session=00000002"
    assert hive_label(hive) == "AABBCCDD/00000002"
    assert hive_label(tmp_path / "frames") == "frames"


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


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_verbosity_map_clamps_past_the_ends() -> None:
    assert VERBOSITY_LEVELS == {
        -2: logging.WARNING,
        -1: NOTICE,
        0: logging.INFO,
        1: logging.DEBUG,
        2: TRACE,
    }
    assert level_for_verbosity(0) == logging.INFO
    assert level_for_verbosity(1) == logging.DEBUG
    assert level_for_verbosity(2) == TRACE
    assert level_for_verbosity(4) == TRACE
    assert level_for_verbosity(-1) == NOTICE
    assert level_for_verbosity(-2) == logging.WARNING
    assert level_for_verbosity(-4) == logging.WARNING


def test_configure_logging_uses_a_stream_handler_when_not_a_tty() -> None:
    stream = io.StringIO()
    configure_logging(verbosity=0, stream=stream)
    log = logging.getLogger("canedge_cyphal")
    assert log.propagate is False
    assert log.level == logging.INFO
    assert isinstance(log.handlers[-1], logging.StreamHandler)
    log.info("AABBCCDD/00000002 1 file (1.0 MiB)")
    text = stream.getvalue()
    assert " INFO AABBCCDD/00000002 1 file (1.0 MiB)" in text
    assert re.match(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} INFO ", text)
    assert LOG_TIME_FORMAT == "%Y-%m-%d %H:%M:%S"


def test_stream_handler_prints_trace_and_notice_names() -> None:
    stream = io.StringIO()
    configure_logging(verbosity=2, stream=stream)
    log = get_logger("canedge_cyphal")
    log.trace("skip line")
    log.notice("no files to convert")
    text = stream.getvalue()
    assert " TRACE skip line" in text
    assert " NOTICE no files to convert" in text


def test_configure_logging_uses_rich_on_a_tty() -> None:
    from rich.logging import RichHandler

    stream = _Tty()
    configure_logging(verbosity=2, stream=stream)
    log = get_logger("canedge_cyphal")
    assert log.level == TRACE
    handler = log.handlers[-1]
    assert isinstance(handler, RichHandler)
    from rich.style import Style

    assert handler.console.get_style("logging.level.trace") == Style.parse("dim cyan")
    assert handler.console.get_style("logging.level.notice") == Style.parse("cyan")
    assert handler.console.get_style("logging.level.debug") == Style.parse("green")
    log.trace("skip line")
    log.notice("no files to convert")
    text = stream.getvalue()
    assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", text)
    assert "TRACE" in text
    assert "NOTICE" in text
    assert "skip line" in text
    assert "no files to convert" in text
