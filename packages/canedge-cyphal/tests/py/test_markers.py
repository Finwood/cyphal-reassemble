import logging
import socket
from pathlib import Path

from canedge_cyphal.markers import write_error_marker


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


def test_error_marker_records_host_os_and_versions(tmp_path: Path):
    target = tmp_path / "00000001-66019E14.MF4.error"
    write_error_marker(
        target,
        stage="mf4",
        subject=tmp_path / "00000001-66019E14.MF4",
        error=RuntimeError("bad mdf"),
        stderr="tail line",
        session="AABBCCDD/00000007",
    )
    text = target.read_text()
    assert "stage: mf4" in text
    assert "error: RuntimeError: bad mdf" in text
    assert "stderr: tail line" in text
    assert f"hostname: {socket.gethostname()}" in text
    assert "os: " in text
    assert "canedge-cyphal: " in text
    assert "cyphal-reassemble: " in text
    assert "time: " in text
    assert "path: " in text
