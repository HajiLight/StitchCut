"""Unit tests for domain models."""

from pathlib import Path
from stitchcut.core.models import (
    AudioStreamInfo,
    MediaMetadata,
    TaskItem,
    TaskStatus,
    TaskType,
    TimeRange,
)


def test_time_range_duration_calculation():
    tr1 = TimeRange(start_seconds=10.0, end_seconds=35.5)
    assert tr1.get_duration() == 25.5

    tr_open = TimeRange(start_seconds=10.0, end_seconds=None, is_to_end=True)
    assert tr_open.get_duration() is None
    assert tr_open.get_duration(total_duration=100.0) == 90.0


def test_media_metadata_properties():
    audio = AudioStreamInfo(
        index=0,
        codec_name="pcm_s16le",
        sample_rate=48000,
        channels=2,
        channel_layout="stereo",
        bit_depth=16,
    )
    meta = MediaMetadata(
        path=Path("/tmp/sample.wav"),
        format_name="wav",
        duration=120.0,
        size_bytes=1024,
        audio_streams=(audio,),
        video_streams=(),
    )
    assert meta.has_audio is True
    assert meta.has_video is False
    assert meta.primary_audio == audio
    assert meta.primary_video is None


def test_task_item_initialization():
    item = TaskItem(
        task_id="test_01",
        task_type=TaskType.CUT,
        source_description="sample.wav",
        target_description="sample_cut.wav",
    )
    assert item.status == TaskStatus.PENDING
    assert item.progress == 0.0
    assert item.ffmpeg_command == []


def test_a_task_without_a_source_description_shows_its_name():
    item = TaskItem(task_type=TaskType.CUT, name="Wywiad - fragment")
    assert item.source_description == "Wywiad - fragment"
