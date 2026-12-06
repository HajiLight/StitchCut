"""Unit tests for audio and media validation."""

from pathlib import Path

from stitchcut.services.audio_validator import validate_merged_file, validate_output_file


def test_validate_nonexistent_file(tmp_path: Path):
    missing = tmp_path / "does_not_exist.wav"
    res = validate_output_file(missing)
    assert res.is_valid is False
    assert "does not exist" in res.error_message


def test_validate_empty_file(tmp_path: Path):
    empty = tmp_path / "empty.wav"
    empty.touch()
    res = validate_output_file(empty)
    assert res.is_valid is False
    assert "is empty (0 bytes)" in res.error_message


def test_validate_valid_file(make_synthetic_audio):
    audio = make_synthetic_audio("good.wav", duration_sec=3.0)
    res = validate_output_file(audio, expected_duration=3.0)
    assert res.is_valid is True
    assert 2.9 <= res.duration <= 3.1
    assert res.size_bytes > 0
    assert res.error_message is None


def test_validate_duration_mismatch(make_synthetic_audio):
    audio = make_synthetic_audio("short.wav", duration_sec=2.0)
    # Expect 5.0 seconds when file is 2.0s -> should fail validation
    res = validate_output_file(audio, expected_duration=5.0)
    assert res.is_valid is False
    assert "Duration mismatch" in res.error_message


def test_validate_merged_file_sums_inputs(make_synthetic_audio, tmp_path: Path):
    f1 = make_synthetic_audio("part1.wav", duration_sec=2.0)
    f2 = make_synthetic_audio("part2.wav", duration_sec=3.0)
    merged = make_synthetic_audio("merged.wav", duration_sec=5.0)

    res = validate_merged_file(merged, [f1, f2])
    assert res.is_valid is True
    assert 4.9 <= res.duration <= 5.1
