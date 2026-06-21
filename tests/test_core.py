from __future__ import annotations

import pytest

from lhs_hotplate.core import (
    SnapshotFrame,
    command_help_text,
    parse_hex_bytes,
    ramp_c_from_raw,
    ramp_raw_from_c,
    stir_raw_from_rpm,
    stir_rpm_from_raw,
    temp_c_from_raw,
    temp_f_from_raw,
    temp_raw_from_c,
    temp_raw_from_f,
)


def test_temperature_conversions_match_protocol_examples() -> None:
    assert temp_raw_from_c(100) == 0x4650
    assert temp_raw_from_f(212) == 0x4650
    assert temp_raw_from_c(50) == 0x34BC
    assert temp_raw_from_f(122) == 0x34BC
    assert temp_c_from_raw(0x4650) == 100
    assert temp_f_from_raw(0x4650) == 212


def test_stir_and_ramp_conversions_match_protocol_examples() -> None:
    assert stir_raw_from_rpm(300) == 0x1E
    assert stir_rpm_from_raw(0x1E) == 300
    assert ramp_raw_from_c(10) == 0x5A
    assert ramp_c_from_raw(0x5A) == 10


def test_snapshot_frame_decodes_little_endian_fields() -> None:
    frame = SnapshotFrame.from_bytes(bytes.fromhex("00 6D 00 00 4D 38 50 46 00 00"))

    assert frame.status_b1 == 0
    assert frame.stir_measured_rpm == 1090
    assert frame.plate_temp_raw == 0x384D
    assert frame.active_setpoint_raw == 0x4650
    assert frame.frame_bytes == (0x00, 0x6D, 0x00, 0x00, 0x4D, 0x38, 0x50, 0x46, 0x00, 0x00)


def test_parse_hex_bytes_accepts_spaces_and_commas() -> None:
    assert parse_hex_bytes("41 50,46") == b"APF"


def test_command_help_rejects_unknown_topic() -> None:
    with pytest.raises(KeyError):
        command_help_text("not-a-command")
