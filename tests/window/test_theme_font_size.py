"""The theme keeps a real font size."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QApplication

from stitchcut.ui.main_window import MainWindow


class TestFontSize:
    """Attacks Qt font point-size corruption caused by pixel-size stylesheets in theme.py."""

    def test_the_theme_keeps_a_real_font_size(self, tmp_path: Path) -> None:
        """The theme keeps a real font size.

        Earlier: theme.py sets 'font-size: 13px', corrupting QFont pointSize to -1 across all widgets."""
        win = MainWindow(config_dir=tmp_path)
        win.show()
        QApplication.processEvents()

        # Applying dark or light theme resets QWidget font to pixelSize=13, which makes pointSize() return -1
        f = win.font()

        # Earlier: theme.py uses 'font-size: 13px'. Qt specification sets pointSize() to -1 when pixelSize is used!
        # When any component queries pointSize() or Qt recalculates metrics, pointSize is invalid (-1).
        assert f.pointSize() > 0, (
            f"Stylesheet 'font-size: 13px' corrupted widget font pointSize to {f.pointSize()}! "
            "Must use pt or ensure valid pointSize > 0!"
        )

        win.close()
