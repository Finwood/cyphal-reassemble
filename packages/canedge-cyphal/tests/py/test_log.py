from pathlib import Path

from canedge_cyphal.log import count_noun, format_duration, format_mib, session_label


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
