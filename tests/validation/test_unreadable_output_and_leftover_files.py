"""Error paths around files the program does not control: an output file whose details cannot be read,
and half-written workspace copies that cannot be listed or removed at start-up."""

import logging
from pathlib import Path

from stitchcut.services.audio_validator import validate_output_file
from stitchcut.services.workspace import WorkspaceService


def test_an_output_file_whose_details_cannot_be_read_is_reported_in_the_user_language(tmp_path, monkeypatch):
    """The file is reported as present, but reading its size fails (removed in the meantime, no access)."""
    output = tmp_path / "gone.wav"
    real_exists = Path.exists
    monkeypatch.setattr(Path, "exists", lambda self: True if self == output else real_exists(self))

    for language, expected in (
        ("pl", "Nie udało się odczytać informacji o pliku wynikowym."),
        ("en", "Failed to read output file information."),
    ):
        result = validate_output_file(output, language=language)
        assert result.is_valid is False
        assert result.user_message == expected
        assert "Failed to inspect output file stats" in result.error_message


def test_a_data_folder_that_cannot_be_listed_does_not_stop_the_start(tmp_path, monkeypatch, caplog):
    def refuse(self):
        raise PermissionError("no access")

    # The start lists the folder with iterdir (since fa9016e it also looks for its own lists of
    # input files, concat_*.txt); before, with glob.
    monkeypatch.setattr(Path, "iterdir", refuse)
    with caplog.at_level(logging.WARNING, logger="stitchcut.services.workspace"):
        service = WorkspaceService(config_dir=tmp_path)

    assert service.workspace_file == tmp_path.resolve() / "workspace.json"
    assert "Could not list leftover temp files" in caplog.text


def test_a_leftover_copy_that_cannot_be_removed_stays_and_the_rest_are_removed(tmp_path, monkeypatch, caplog):
    locked = tmp_path / ".tmp_locked"
    free = tmp_path / ".tmp_free"
    locked.write_text("{", encoding="utf-8")
    free.write_text("{", encoding="utf-8")
    real_unlink = Path.unlink

    def unlink(self, missing_ok=False):
        if self.name == locked.name:
            raise PermissionError("open in another program")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    with caplog.at_level(logging.DEBUG, logger="stitchcut.services.workspace"):
        WorkspaceService(config_dir=tmp_path)

    assert locked.exists()
    assert not free.exists()
    assert "Could not remove leftover temp file" in caplog.text
