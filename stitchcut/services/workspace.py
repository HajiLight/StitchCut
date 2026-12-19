"""Session state and application settings persistence.

Responsible for:
- Saving and loading full application workspace state to workspace.json.
- Transactional atomic file writing (.tmp + os.replace).
- Resilient recovery from corrupted JSON files with automated .corrupted backup.
- No texts for the user here: the views translate what they show.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import re
from typing import Any
import uuid

from stitchcut.core.paths import get_app_data_dir, quick_resolve
from stitchcut.services.saved_state import keep_copy_of_damaged_file

from stitchcut.core.models import (
    AACConfig,
    AudioOutputFormat,
    CutMode,
    MP3Config,
)

logger = logging.getLogger(__name__)

# The files the command builder writes into the data folder: lists of input files (concat_*, filter_*)
# and the cover of an OGG or OPUS cut (ffmetadata_*).
OWN_TEMP_LIST = re.compile(r"(?:concat|filter|ffmetadata)_[0-9a-f]{8}\.txt")


def read_saved_language(config_dir: Path) -> str:
    """The language saved in workspace.json, for what is shown before the window exists.

    Only reads: no copy of a damaged file, no clean-up (another copy of the program may be
    using the folder).  The default of the settings ("en") when nothing usable is there.
    """
    try:
        with open(Path(config_dir) / "workspace.json", "r", encoding="utf-8") as f:
            data = json.load(f)
        language = data["settings"]["language"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return AppSettings.language
    return language if language in ("en", "pl") else AppSettings.language


class WorkspaceUnreadError(OSError):
    """workspace.json could not be read at start, so the state in use must not replace it."""


@dataclass
class MergeViewState:
    """State of the Merge / Stitching view."""
    file_paths: list[Path] = field(default_factory=list)
    selected_template: str = "custom"
    custom_name: str = ""
    output_dir: Path | None = None
    target_format: str = "auto"


@dataclass
class CutViewState:
    """State of the Cut / Slicing view."""
    source_path: Path | None = None
    ranges_text: str = ""
    selected_template: str = "{source}_{start}-{end}"
    cut_mode: CutMode = CutMode.ORIGINAL
    selected_formats: list[AudioOutputFormat] = field(
        default_factory=lambda: [AudioOutputFormat.ORIGINAL]
    )
    mp3_config: MP3Config = field(default_factory=MP3Config)
    aac_config: AACConfig = field(default_factory=AACConfig)
    output_dir: Path | None = None
    # "To end of file" was ticked: the end field is then not the end of the range.
    to_end: bool = False
    # The start, the end and the label exactly as they stood in their fields; None in a file of
    # StitchCut 0.1.2 or older, which has them only glued together in ranges_text.
    range_fields: tuple[str, str, str] | None = None


@dataclass
class AppSettings:
    """Global application settings and environment preferences."""
    language: str = "en"  # "en", "pl"
    theme: str = "dark"   # "dark", "light"
    startup_mode: str = "restore_session"  # "restore_session", "ask_welcome", "clean_start"
    custom_ffmpeg_path: Path | None = None
    custom_ffprobe_path: Path | None = None
    active_tab_index: int = 0
    window_geometry: dict[str, int] | None = field(
        default_factory=lambda: {"width": 1280, "height": 800}
    )
    # "Do not show this window for lossless conversions" was ticked in the conversion plan.
    suppress_lossless_plan_dialog: bool = False


@dataclass
class RecentFiles:
    """MRU lists of sources and destination folders."""
    recent_sources: list[Path] = field(default_factory=list)
    last_merge_output_dir: Path | None = None
    last_cut_output_dir: Path | None = None

    def add_recent_source(self, path: Path, max_items: int = 10) -> None:
        """Adds a path to recent sources at position 0, deduplicating and limiting length."""
        resolved = quick_resolve(path)
        if resolved in self.recent_sources:
            self.recent_sources.remove(resolved)
        self.recent_sources.insert(0, resolved)
        if len(self.recent_sources) > max_items:
            self.recent_sources = self.recent_sources[:max_items]


@dataclass
class WorkspaceState:
    """Full snapshot of user workspace and preferences."""
    merge_view: MergeViewState = field(default_factory=MergeViewState)
    cut_view: CutViewState = field(default_factory=CutViewState)
    settings: AppSettings = field(default_factory=AppSettings)
    recent: RecentFiles = field(default_factory=RecentFiles)


class WorkspaceService:
    """Service managing atomic serialization and recovery of WorkspaceState."""

    def __init__(self, config_dir: Path | None = None) -> None:
        if config_dir is not None:
            self.config_dir = Path(config_dir).resolve()
        else:
            self.config_dir = get_app_data_dir()

        self.workspace_file = self.config_dir / "workspace.json"
        # workspace.json was there but could not be read (held by another program): the defaults
        # in use are not the user's settings, so they must never replace the file.
        self.file_unread = False
        # The copy kept when workspace.json was found damaged (the defaults are then used).
        self.damaged_copy: Path | None = None
        self._remove_leftover_temp_files()

    def _remove_leftover_temp_files(self) -> None:
        """Removes half-written copies left by a save that was cut off (the program was killed).

        Also the lists of input files of a task that never started FFmpeg (the window closed or
        the program was killed while it was being prepared): they hold the user's file paths.
        Only one copy of the program uses this folder, so nothing is using them now.
        """
        try:
            leftovers = [
                p for p in self.config_dir.iterdir()
                if (p.name.startswith(".tmp_") or OWN_TEMP_LIST.fullmatch(p.name)) and p.is_file()
            ]
        except FileNotFoundError:
            return
        except OSError as e:
            logger.warning("Could not list leftover temp files in %s: %s", self.config_dir, e)
            return
        for tmp_f in leftovers:
            try:
                tmp_f.unlink()
            except OSError as e:  # still open in another program: removed on a later start
                logger.debug("Could not remove leftover temp file %s: %s", tmp_f, e)


    def save(self, state: WorkspaceState) -> Path:
        """Atomically saves the workspace state to workspace.json.

        Raises WorkspaceUnreadError, writing nothing, when the file could not be read at start.
        """
        if self.file_unread and self.workspace_file.exists():
            raise WorkspaceUnreadError(f"{self.workspace_file} was not read, so it is not replaced")
        self.config_dir.mkdir(parents=True, exist_ok=True)
        temp_file = self.config_dir / f".tmp_{uuid.uuid4().hex[:8]}_workspace.json"

        data = self._state_to_dict(state)

        try:
            with open(temp_file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())

            os.replace(temp_file, self.workspace_file)
            logger.info("Successfully saved workspace state to %s", self.workspace_file)
            return self.workspace_file
        except OSError as e:
            logger.error("Failed to save workspace state to %s: %s", self.workspace_file, e)
            if temp_file.exists():
                try:
                    temp_file.unlink()
                except OSError as cleanup_err:
                    logger.warning("Could not remove temp workspace file %s: %s", temp_file, cleanup_err)
            raise

    def load(self) -> WorkspaceState:
        """Loads workspace state from workspace.json, recovering gracefully if corrupted."""
        if not self.workspace_file.exists():
            logger.debug("No existing workspace file at %s, returning defaults", self.workspace_file)
            return WorkspaceState()

        try:
            with open(self.workspace_file, "r", encoding="utf-8") as f:
                data = json.load(f)

            if not isinstance(data, dict):
                raise ValueError(f"Workspace file content is not a JSON object: {type(data)}")

            return self._dict_to_state(data)

        except (json.JSONDecodeError, ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError) as e:
            logger.warning(
                "Workspace file at %s is corrupted or invalid (%s). Preserving copy as .corrupted and resetting to defaults.",
                self.workspace_file,
                e,
            )
            self._preserve_corrupted_file()
            return WorkspaceState()
        except OSError as e:
            # Not "empty": the content is just unreadable right now (antivirus, OneDrive).
            logger.error("I/O error reading workspace file at %s: %s", self.workspace_file, e)
            self.file_unread = True
            return WorkspaceState()

    def _preserve_corrupted_file(self) -> None:
        """Keeps one copy of the damaged workspace.json (.corrupted, .corrupted.2 ...) and remembers it."""
        self.damaged_copy = keep_copy_of_damaged_file(self.workspace_file)

    def _state_to_dict(self, state: WorkspaceState) -> dict[str, Any]:
        """Serializes WorkspaceState to a JSON-compatible dictionary."""
        return {
            "version": 1,
            "merge_view": {
                "file_paths": [str(p) for p in state.merge_view.file_paths],
                "selected_template": state.merge_view.selected_template,
                "custom_name": state.merge_view.custom_name,
                "output_dir": str(state.merge_view.output_dir) if state.merge_view.output_dir else None,
                "target_format": state.merge_view.target_format,
            },
            "cut_view": {
                "source_path": str(state.cut_view.source_path) if state.cut_view.source_path else None,
                "ranges_text": state.cut_view.ranges_text,
                "selected_template": state.cut_view.selected_template,
                "cut_mode": state.cut_view.cut_mode.value if hasattr(state.cut_view.cut_mode, "value") else str(state.cut_view.cut_mode),
                "selected_formats": [fmt.value if hasattr(fmt, "value") else str(fmt) for fmt in state.cut_view.selected_formats],
                "mp3_config": {
                    "bitrate_kbps": state.cut_view.mp3_config.bitrate_kbps,
                    "vbr": state.cut_view.mp3_config.vbr,
                    "channels": state.cut_view.mp3_config.channels,
                    "sample_rate": state.cut_view.mp3_config.sample_rate,
                },
                "aac_config": {
                    "bitrate_kbps": state.cut_view.aac_config.bitrate_kbps,
                },
                "output_dir": str(state.cut_view.output_dir) if state.cut_view.output_dir else None,
                "to_end": state.cut_view.to_end,
                "range_fields": list(state.cut_view.range_fields) if state.cut_view.range_fields else None,
            },
            "settings": {
                "language": state.settings.language,
                "theme": state.settings.theme,
                "startup_mode": state.settings.startup_mode,
                "custom_ffmpeg_path": str(state.settings.custom_ffmpeg_path) if state.settings.custom_ffmpeg_path else None,
                "custom_ffprobe_path": str(state.settings.custom_ffprobe_path) if state.settings.custom_ffprobe_path else None,
                "active_tab_index": state.settings.active_tab_index,
                "window_geometry": state.settings.window_geometry,
                "suppress_lossless_plan_dialog": state.settings.suppress_lossless_plan_dialog,
            },
            "recent": {
                "recent_sources": [str(p) for p in state.recent.recent_sources],
                "last_merge_output_dir": str(state.recent.last_merge_output_dir) if state.recent.last_merge_output_dir else None,
                "last_cut_output_dir": str(state.recent.last_cut_output_dir) if state.recent.last_cut_output_dir else None,
            },
        }

    def _dict_to_state(self, data: dict[str, Any]) -> WorkspaceState:
        """Constructs a WorkspaceState from serialized dictionary with defensive defaults."""
        merge_data = data.get("merge_view")
        if merge_data is not None and not isinstance(merge_data, dict):
            raise TypeError(f"merge_view must be a dict, got {type(merge_data)}")
        merge_data = merge_data or {}

        cut_data = data.get("cut_view")
        if cut_data is not None and not isinstance(cut_data, dict):
            raise TypeError(f"cut_view must be a dict, got {type(cut_data)}")
        cut_data = cut_data or {}

        settings_data = data.get("settings")
        if settings_data is not None and not isinstance(settings_data, dict):
            raise TypeError(f"settings must be a dict, got {type(settings_data)}")
        settings_data = settings_data or {}

        recent_data = data.get("recent")
        if recent_data is not None and not isinstance(recent_data, dict):
            raise TypeError(f"recent must be a dict, got {type(recent_data)}")
        recent_data = recent_data or {}

        # Merge View
        file_paths = [Path(p) for p in merge_data.get("file_paths", []) if isinstance(p, str)]
        merge_output_dir = Path(merge_data["output_dir"]) if merge_data.get("output_dir") else None
        merge_view = MergeViewState(
            file_paths=file_paths,
            selected_template=str(merge_data.get("selected_template", "custom")),
            custom_name=str(merge_data.get("custom_name", "")),
            output_dir=merge_output_dir,
            target_format=str(merge_data.get("target_format", "auto")),
        )

        # Cut View
        source_path = Path(cut_data["source_path"]) if cut_data.get("source_path") else None
        cut_output_dir = Path(cut_data["output_dir"]) if cut_data.get("output_dir") else None

        cut_mode = CutMode.from_saved(cut_data.get("cut_mode", CutMode.ORIGINAL.value))

        raw_fmts = cut_data.get("selected_formats", [AudioOutputFormat.ORIGINAL.value])
        selected_formats: list[AudioOutputFormat] = []
        for f_str in raw_fmts:
            try:
                selected_formats.append(AudioOutputFormat(f_str))
            except ValueError:
                logger.debug("Ignoring unrecognized audio output format '%s' in workspace state", f_str)
        if not selected_formats:
            selected_formats = [AudioOutputFormat.ORIGINAL]

        mp3_raw = cut_data.get("mp3_config", {})
        try:
            mp3_config = MP3Config(
                bitrate_kbps=int(mp3_raw.get("bitrate_kbps", 192)),
                vbr=bool(mp3_raw.get("vbr", False)),
                channels=mp3_raw.get("channels", "original"),
                sample_rate=int(mp3_raw["sample_rate"]) if mp3_raw.get("sample_rate") else None,
            )
        except (ValueError, TypeError):
            mp3_config = MP3Config()

        aac_raw = cut_data.get("aac_config", {})
        try:
            aac_config = AACConfig(
                bitrate_kbps=int(aac_raw.get("bitrate_kbps", 192))
            )
        except (ValueError, TypeError):
            aac_config = AACConfig()

        fields_raw = cut_data.get("range_fields")
        fields_are_good = isinstance(fields_raw, list) and len(fields_raw) == 3 and all(isinstance(f, str) for f in fields_raw)

        cut_view = CutViewState(
            source_path=source_path,
            ranges_text=str(cut_data.get("ranges_text", "")),
            selected_template=str(cut_data.get("selected_template", "{source}_{start}-{end}")),
            cut_mode=cut_mode,
            selected_formats=selected_formats,
            mp3_config=mp3_config,
            aac_config=aac_config,
            output_dir=cut_output_dir,
            to_end=cut_data.get("to_end") is True,
            range_fields=tuple(fields_raw) if fields_are_good else None,
        )

        # Settings
        custom_ffmpeg = Path(settings_data["custom_ffmpeg_path"]) if settings_data.get("custom_ffmpeg_path") else None
        custom_ffprobe = Path(settings_data["custom_ffprobe_path"]) if settings_data.get("custom_ffprobe_path") else None
        settings = AppSettings(
            language=str(settings_data.get("language", "en")),
            theme=str(settings_data.get("theme", "dark")),
            startup_mode=str(settings_data.get("startup_mode", "restore_session")),
            custom_ffmpeg_path=custom_ffmpeg,
            custom_ffprobe_path=custom_ffprobe,
            active_tab_index=int(settings_data.get("active_tab_index", 0)),
            window_geometry=settings_data.get("window_geometry") if settings_data.get("window_geometry") is not None else {"width": 1280, "height": 800},
            suppress_lossless_plan_dialog=settings_data.get("suppress_lossless_plan_dialog") is True,
        )

        # Recent
        recent_sources = [Path(p) for p in recent_data.get("recent_sources", []) if isinstance(p, str)]
        last_merge_out = Path(recent_data["last_merge_output_dir"]) if recent_data.get("last_merge_output_dir") else None
        last_cut_out = Path(recent_data["last_cut_output_dir"]) if recent_data.get("last_cut_output_dir") else None

        recent = RecentFiles(
            recent_sources=recent_sources[:10],
            last_merge_output_dir=last_merge_out,
            last_cut_output_dir=last_cut_out,
        )

        return WorkspaceState(
            merge_view=merge_view,
            cut_view=cut_view,
            settings=settings,
            recent=recent,
        )
