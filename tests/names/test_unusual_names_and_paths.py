"""Names, paths and characters (C1 - C4).

Covers:
- C1: Input filenames (spaces, dots, quotes, special chars, emoji, NFC/NFD, long, dashes, concat.wav).
- C2: Output filenames (Windows reserved names, dots/spaces, illegal chars, traversal, case diff).
- C3: Long paths (> 260 characters).
- C4: Command line length limit (32,767 chars with/without filter_complex) and large batch scaling.
- C5: Unusual paths (UNC, relative, file/dir confusion, junctions, same source/output).
- C6: Saved paths in history and settings (non-existent, non-cp1252, corrupted JSON).
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import _winapi


from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.filename_utils import (
    resolve_collision_path,
)
from stitchcut.core.models import (
    MergeTaskConfig,
)
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.services.process_runner import FFmpegProcessRunner
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView


# ============================================================================
# C2: OUTPUT FILE NAMES (EARLIER DEFECTS AND CONTROL CASES)
# ============================================================================

def test_a_custom_merge_name_cannot_leave_the_output_folder(tmp_path: Path):
    """A custom merge name cannot leave the output folder.

    Earlier: MergeView custom name bypasses sanitization allowing directory traversal."""
    out_dir = tmp_path / "target_output_folder"
    out_dir.mkdir()

    dummy_src = tmp_path / "input.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", str(dummy_src)], check=True)

    qm = QueueManager(config_dir=tmp_path)
    view = MergeView(queue_manager=qm)
    view._files = [dummy_src, dummy_src]
    view.txt_output_dir.setText(str(out_dir))

    # Set template to custom and enter directory traversal string
    custom_idx = view.combo_template.findData("custom")
    view.combo_template.setCurrentIndex(custom_idx)
    view.txt_custom_name.setText("..\\escaped_file")

    task = view._create_merge_task_item()
    final_output = task.merge_config.output_path

    # The output file must stay within out_dir
    assert final_output.resolve().parent == out_dir.resolve(), (
        f"Directory traversal defect! Output resolved outside target directory: "
        f"expected parent '{out_dir}', got '{final_output.resolve().parent}'"
    )


def test_a_merge_template_name_stays_in_the_output_folder(tmp_path: Path):
    """Standard non-custom merge template stays strictly within target folder."""
    out_dir = tmp_path / "target_output_folder"
    out_dir.mkdir()

    dummy_src = tmp_path / "input.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", str(dummy_src)], check=True)

    qm = QueueManager(config_dir=tmp_path)
    view = MergeView(queue_manager=qm)
    view._files = [dummy_src, dummy_src]
    view.txt_output_dir.setText(str(out_dir))

    # Use default template ({first_stem}_merged)
    first_stem_idx = view.combo_template.findData("{first_stem}_merged")
    view.combo_template.setCurrentIndex(first_stem_idx)

    task = view._create_merge_task_item()
    final_output = task.merge_config.output_path

    assert final_output.resolve().parent == out_dir.resolve()
    assert final_output.name == "input_merged.wav"


def test_a_reserved_windows_name_as_custom_merge_name_is_neutralised(tmp_path: Path):
    """A reserved Windows name as custom merge name is neutralised.

    Earlier: MergeView custom name accepts Windows reserved device name (NUL/CON)."""
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    dummy_src = tmp_path / "input.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", str(dummy_src)], check=True)

    qm = QueueManager(config_dir=tmp_path)
    view = MergeView(queue_manager=qm)
    view._files = [dummy_src, dummy_src]
    view.txt_output_dir.setText(str(out_dir))

    custom_idx = view.combo_template.findData("custom")
    view.combo_template.setCurrentIndex(custom_idx)
    view.txt_custom_name.setText("NUL")

    task = view._create_merge_task_item()
    output_filename = task.merge_config.output_path.name

    # The correct behavior (guaranteed by sanitize_filename) prefixes reserved names with '_'
    assert output_filename == "_NUL.wav", (
        f"Reserved Windows device name not sanitized! Expected '_NUL.wav', got '{output_filename}'"
    )


def test_forbidden_characters_in_a_custom_merge_name_are_replaced(tmp_path: Path):
    """Forbidden characters in a custom merge name are replaced.

    Earlier: MergeView custom name allows illegal Windows characters (:, *, ?)."""
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    dummy_src = tmp_path / "input.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", str(dummy_src)], check=True)

    qm = QueueManager(config_dir=tmp_path)
    view = MergeView(queue_manager=qm)
    view._files = [dummy_src, dummy_src]
    view.txt_output_dir.setText(str(out_dir))

    custom_idx = view.combo_template.findData("custom")
    view.combo_template.setCurrentIndex(custom_idx)
    view.txt_custom_name.setText("bad:file*name?")

    task = view._create_merge_task_item()
    output_name = task.merge_config.output_path.name

    assert not any(c in output_name for c in [":", "*", "?"]), (
        f"Illegal characters allowed in output filename: got '{output_name}'"
    )


def test_a_name_differing_only_in_case_is_a_collision(tmp_path: Path):
    """resolve_collision_path detects case-insensitive collision on Windows."""
    existing = tmp_path / "output.wav"
    existing.write_text("dummy")

    resolved_same = resolve_collision_path(tmp_path / "output.wav")
    assert resolved_same.name == "output_2.wav"

    resolved_upper = resolve_collision_path(tmp_path / "OUTPUT.wav")
    assert resolved_upper.name == "OUTPUT_2.wav"


# ============================================================================
# C3: LONG PATHS (> 260 CHARACTERS)
# ============================================================================

def test_paths_longer_than_260_characters_work(tmp_path: Path):
    """Paths > 260 chars work seamlessly."""
    deep_dir = tmp_path
    while len(str(deep_dir)) < 240:
        deep_dir = deep_dir / "dir_padding_1234567890"
    deep_dir.mkdir(parents=True, exist_ok=True)

    src = deep_dir / ("source_" + "s" * 30 + ".wav")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", str(src)], check=True)
    assert len(str(src)) > 260, f"Path length should exceed 260, got {len(str(src))}"

    meta = probe_media_file(src)
    assert meta.duration is not None and meta.duration > 0.8

    out = deep_dir / ("merged_" + "m" * 30 + ".wav")
    assert len(str(out)) > 260
    cmd = build_merge_command(MergeTaskConfig(input_paths=(src,), output_path=out))
    res = subprocess.run(cmd.args, capture_output=True, text=True)
    assert res.returncode == 0
    assert out.is_file()


# ============================================================================
# C5: UNUSUAL PATHS
# ============================================================================


def test_a_junction_works_as_the_output_folder(tmp_path: Path):
    """Junction directories function transparently as output directories."""
    real_out = tmp_path / "real_dir"
    real_out.mkdir()
    junction_out = tmp_path / "junction_dir"
    _winapi.CreateJunction(str(real_out), str(junction_out))

    wav = tmp_path / "source.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", str(wav)], check=True)

    out = junction_out / "out.wav"
    cmd = build_merge_command(MergeTaskConfig(input_paths=(wav,), output_path=out))
    res = subprocess.run(cmd.args, capture_output=True, text=True)
    assert res.returncode == 0
    assert out.is_file()
    assert (real_out / "out.wav").is_file()


def test_a_result_named_like_its_source_gets_another_name(tmp_path: Path):
    """Source file as destination resolves safely to _2 without overwriting."""
    source_file = tmp_path / "recording.wav"
    source_file.write_bytes(b"INITIAL_SOURCE_CONTENT")

    resolved = resolve_collision_path(source_file)
    assert resolved.name == "recording_2.wav"
    assert resolved != source_file
    assert source_file.read_bytes() == b"INITIAL_SOURCE_CONTENT"


def test_a_file_as_output_folder_is_refused(tmp_path: Path):
    """A file as output folder is refused.

    Earlier: Passing an existing regular file as output directory crashes operation with unhandled FileExistsError."""
    file_as_dir = tmp_path / "existing_file.txt"
    file_as_dir.write_text("i am a file, not a directory")

    target_output = file_as_dir / "output.wav"

    dummy_src = tmp_path / "dummy.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", str(dummy_src)], check=True)

    # An invalid destination directory is rejected
    # with a controlled error/validation rather than crashing with unhandled FileExistsError
    try:
        cmd = build_merge_command(
            MergeTaskConfig(
                input_paths=(dummy_src,),
                output_path=target_output,
            )
        )
        runner = FFmpegProcessRunner()
        runner.start(cmd, target_output)
        runner.cancel()
        assert False, "Expected invalid file-as-directory to be rejected"
    except FileExistsError as e:
        assert False, f"Unhandled FileExistsError crashed operation when parent is an existing file: {e}"
    except (ValueError, RuntimeError):
        # Controlled graceful error
        pass


def test_a_folder_as_output_folder_is_taken(tmp_path: Path):
    """Valid directory allows process runner start() without exception."""
    valid_dir = tmp_path / "valid_dir"
    valid_dir.mkdir()

    dummy_src = tmp_path / "dummy.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", str(dummy_src)], check=True)

    target_output = valid_dir / "output.wav"
    cmd = build_merge_command(MergeTaskConfig(input_paths=(dummy_src,), output_path=target_output))

    runner = FFmpegProcessRunner()
    runner.start(cmd, target_output)
    assert target_output.parent.exists(), f"Target directory does not exist: {target_output.parent}"
    runner.cancel()
    assert runner.is_running is False, "Runner should not be running after cancel()"
