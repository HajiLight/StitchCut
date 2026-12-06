"""Unit & integration tests for audio_metadata probing and compatibility checking."""


from stitchcut.core.audio_metadata import check_stream_compatibility, probe_media_file


def test_probe_synthetic_wav(make_synthetic_audio):
    wav_file = make_synthetic_audio("sample.wav", duration_sec=2.0, sample_rate=44100, channels=2)
    meta = probe_media_file(wav_file)

    assert meta.path == wav_file.resolve()
    assert meta.has_audio is True
    assert meta.has_video is False
    assert 1.9 <= meta.duration <= 2.1
    assert meta.primary_audio is not None
    assert meta.primary_audio.codec_name in ("pcm_s16le", "wav")
    assert meta.primary_audio.sample_rate == 44100
    assert meta.primary_audio.channels == 2


def test_probe_synthetic_flac(make_synthetic_audio):
    flac_file = make_synthetic_audio("sample.flac", duration_sec=3.0, sample_rate=48000, channels=2)
    meta = probe_media_file(flac_file)

    assert meta.has_audio is True
    assert 2.9 <= meta.duration <= 3.1
    assert meta.primary_audio is not None
    assert meta.primary_audio.codec_name == "flac"
    assert meta.primary_audio.sample_rate == 48000


def test_probe_synthetic_mp4_video(make_synthetic_audio):
    mp4_file = make_synthetic_audio("sample.mp4", duration_sec=2.0, sample_rate=44100, channels=2)
    meta = probe_media_file(mp4_file)

    assert meta.has_audio is True
    assert meta.has_video is True
    assert meta.primary_video is not None
    assert meta.primary_video.width == 320
    assert meta.primary_video.height == 240
    assert meta.primary_audio is not None
    assert meta.primary_audio.codec_name == "aac"


def test_stream_compatibility_identical_files(make_synthetic_audio):
    f1 = make_synthetic_audio("f1.wav", duration_sec=2.0, sample_rate=44100, channels=2)
    f2 = make_synthetic_audio("f2.wav", duration_sec=3.0, sample_rate=44100, channels=2)

    m1 = probe_media_file(f1)
    m2 = probe_media_file(f2)

    report = check_stream_compatibility([m1, m2])
    assert report.is_compatible is True
    assert len(report.differences) == 0


def test_stream_compatibility_divergent_sample_rate(make_synthetic_audio):
    f1 = make_synthetic_audio("f1.wav", duration_sec=2.0, sample_rate=44100, channels=2)
    f2 = make_synthetic_audio("f2_48k.wav", duration_sec=2.0, sample_rate=48000, channels=2)

    m1 = probe_media_file(f1)
    m2 = probe_media_file(f2)

    report = check_stream_compatibility([m1, m2])
    assert report.is_compatible is False
    assert any(d.field_name == "sample_rate" for d in report.differences)


def test_stream_compatibility_divergent_codecs(make_synthetic_audio):
    f1 = make_synthetic_audio("f1.wav", duration_sec=2.0, sample_rate=44100, channels=2)
    f2 = make_synthetic_audio("f2.mp3", duration_sec=2.0, sample_rate=44100, channels=2)

    m1 = probe_media_file(f1)
    m2 = probe_media_file(f2)

    report = check_stream_compatibility([m1, m2])
    assert report.is_compatible is False
    assert any(d.field_name == "audio_codec" for d in report.differences)


def test_raw_control_characters_in_the_json_of_ffprobe_are_read(tmp_path, monkeypatch):
    """Older ffprobe builds wrote control characters of a tag (form feed, escape) unescaped.

    Strict JSON refuses them; the program reads such output (json.loads(strict=False)).
    Today's ffprobe escapes them itself, so its output is turned back into the raw form here.
    """
    import subprocess

    from stitchcut.core import audio_metadata

    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", "-metadata", "title=Song\x0cTitle\x1bX",
                    str(tmp_path / "tagged.mp3")], check=True)
    real_run = audio_metadata.run_process
    raw_outputs = []

    def as_older_ffprobe_writes_it(cmd, *args, **kwargs):
        res = real_run(cmd, *args, **kwargs)
        if isinstance(res.stdout, str) and r"\f" in res.stdout:
            res.stdout = res.stdout.replace(r"\f", "\x0c").replace(r"\u001b", "\x1b")
            raw_outputs.append(res.stdout)
        return res

    monkeypatch.setattr(audio_metadata, "run_process", as_older_ffprobe_writes_it)
    audio_metadata.clear_probe_cache()
    meta = probe_media_file(tmp_path / "tagged.mp3")
    assert raw_outputs and "\x0c" in raw_outputs[0], "the JSON was not given raw control characters"
    assert meta.duration > 0.9
