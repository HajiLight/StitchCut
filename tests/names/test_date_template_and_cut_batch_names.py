"""The date range template without a date in the name, and the names of a cut batch."""

from __future__ import annotations

from tests.queue.test_paused_queue_and_ffmpeg_end_off_the_window_thread import (
    _make_tone_wav,
)


def test_the_date_range_template_takes_the_file_date_without_a_date_in_the_name(tmp_path):
    """The date-range template falls back to the file modification time when the
    file names carry no recorder date.

    render_merge_filename_template() instead substitutes '{first_stem}_merged', i.e.
    the user selects 'Date Range' and silently receives the naming of Preset 2
    ('First File').
    """
    import os
    from datetime import datetime

    from stitchcut.core.filename_utils import render_merge_filename_template

    source = tmp_path / "nagranie_bez_daty.wav"
    source.touch()
    stamp = datetime(2023, 5, 17, 14, 30, 0).timestamp()
    os.utime(source, (stamp, stamp))

    rendered = render_merge_filename_template("{first_date}-{last_date}", [source, source], ".wav")
    assert rendered == "2023.05.17-2023.05.17.wav", (
        f"date-range preset ignored mtime and produced {rendered!r} "
        f"(the date range template uses the modification dates)"
    )


def test_the_formats_of_a_cut_batch_never_share_a_file(tmp_path):
    """Each task of a cut batch must own a distinct output path.

    _create_cut_task_items() derives the target extension from the *format*: ORIGINAL
    uses the source suffix and WAV uses 'wav', so for a .wav source both formats render
    the identical filename. resolve_collision_path() is evaluated before either file
    exists, so both tasks receive the same path: two jobs encode the same audio twice
    and the second one is silently committed as a surprise '..._2.wav' (or overwrites
    nothing but wastes the whole run), while the batch still reports success.
    """
    from stitchcut.services.queue_manager import QueueManager
    from stitchcut.ui.cut_view import CutView

    source = _make_tone_wav(tmp_path / "source.wav", 1, 1.0, 440)
    qm = QueueManager(config_dir=tmp_path)
    view = CutView(queue_manager=qm)
    view.set_source(source)
    view.txt_output_dir.setText(str(tmp_path))
    view.txt_start_time.setText("00:00:00")
    view.txt_end_time.setText("00:00:00.500")
    view.chk_fmt_original.setChecked(True)
    view.chk_fmt_wav.setChecked(True)

    time_range = view._get_current_time_range()
    assert time_range is not None
    tasks = view._create_cut_task_items(time_range)
    assert len(tasks) == 2

    paths = [t.cut_config.output_path for t in tasks if t.cut_config]
    formats = [t.cut_config.output_config.format.value for t in tasks if t.cut_config]
    assert len(paths) == len(set(paths)), (
        f"formats {formats} share one output path: {paths[0].name}"
    )
